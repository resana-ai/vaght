"""Requirement matching for ``POST /platform/v1/match/score``.

Three request shapes reach the same endpoint:

* Ahanroba sends ``requirements`` (``must_have``, ``nice_to_have``) and a structured
  ``candidate``. Each requirement is met by the candidate's years of experience, a known skill,
  or, failing those, the closest candidate fact by embedding similarity above
  ``CORE_MATCH_REQUIREMENT_FLOOR``.
* Niroo sends ``criteria`` of ``{criterion, weight, evidence}``: weighted criteria scored against
  the evidence text given with each one.
* Kadr sends ``criteria`` of ``{criterion_id, text, weight}`` and the résumé ``text``; that path is
  scored by the AI layer's ``match_score``.

The route belongs to the AI layer (``api/v1_ai.py``); it calls :func:`requirements` and
:func:`weighted` for the first two shapes.
"""

from typing import Any

import structlog

from resana_core.kit.lexicon import Kind, canonical_skill, concepts_of, years_in
from resana_core.providers.embeddings import cosine
from resana_core.runtime import Runtime
from resana_core.services import semantic

log = structlog.get_logger(__name__)


def _facts(candidate: dict[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if candidate.get("headline"):
        out.append(("headline", str(candidate["headline"])))
    out.extend(("skills", str(s)) for s in candidate.get("skills") or [])
    out.extend(("industries", str(s)) for s in candidate.get("industries") or [])
    for exp in candidate.get("experiences") or []:
        text = " — ".join(str(exp.get(k)) for k in ("title", "company") if exp.get(k))
        if text:
            out.append(("experiences", text))
    if candidate.get("summary"):
        out.append(("summary", str(candidate["summary"])[:500]))
    if candidate.get("city"):
        out.append(("city", str(candidate["city"])))
    return out


async def requirements(
    rt: Runtime,
    *,
    wanted: dict[str, Any],
    candidate: dict[str, Any],
    product: str = "core",
    org_id: str | None = None,
) -> dict[str, Any]:
    settings = rt.settings
    must = [str(x) for x in wanted.get("must_have") or []]
    nice = [str(x) for x in wanted.get("nice_to_have") or []]
    facts = _facts(candidate)
    skills = {canonical_skill(str(s)) for s in candidate.get("skills") or []}
    years = candidate.get("experience_years")
    every = must + nice
    evidence: dict[str, dict[str, Any]] = {}
    pending: list[str] = []
    for item in every:
        need = years_in(item)
        if need is not None:
            if isinstance(years, int) and years >= need:
                evidence[item] = {
                    "requirement": item,
                    "field": "experience_years",
                    "value": str(years),
                    "similarity": 1.0,
                }
            continue
        hit = next((c for c in concepts_of(item, Kind.SKILL) if c.key in skills), None)
        if hit is not None:
            evidence[item] = {
                "requirement": item,
                "field": "skills",
                "value": hit.en,
                "similarity": 1.0,
            }
            continue
        pending.append(item)
    model = "lexicon"
    embedded = (
        await semantic.embed(
            rt, [*pending, *(text for _, text in facts)], product=product, org_id=org_id
        )
        if pending and facts
        else None
    )
    if embedded:
        name, vectors = embedded
        if vectors:
            model = f"embeddings:{name}"
            asked, known = vectors[: len(pending)], vectors[len(pending) :]
            for i, item in enumerate(pending):
                scored = [cosine(asked[i], other) for other in known]
                j = max(range(len(scored)), key=scored.__getitem__)
                if scored[j] >= settings.match_requirement_floor:
                    field, value = facts[j]
                    evidence[item] = {
                        "requirement": item,
                        "field": field,
                        "value": value,
                        "similarity": round(scored[j], 3),
                    }
    met_must = sum(1 for r in must if r in evidence)
    met_nice = sum(1 for r in nice if r in evidence)
    weight = settings.match_must_weight
    score = weight * (met_must / len(must) if must else 1.0) + (1 - weight) * (
        met_nice / len(nice) if nice else settings.match_nice_default
    )
    return {
        "score": round(score, 4),
        "evidence": [evidence[r] for r in every if r in evidence],
        "missing": [r for r in must if r not in evidence],
        "model": model,
    }


async def weighted(
    rt: Runtime,
    *,
    criteria: list[dict[str, Any]],
    product: str = "core",
    org_id: str | None = None,
) -> dict[str, Any]:
    """Niroo's shape: each criterion carries its own evidence text and weight."""
    pairs = [
        (str(c.get("criterion") or ""), str(c.get("evidence") or ""), float(c.get("weight") or 1))
        for c in criteria
    ]
    shares: list[float] = []
    method = "lexical"
    embedded = (
        await semantic.embed(
            rt,
            [p[0] for p in pairs] + [p[1] or p[0] for p in pairs],
            product=product,
            org_id=org_id,
        )
        if pairs
        else None
    )
    if embedded:
        name, vectors = embedded
        method = f"embedding:{name}"
        if vectors:
            half = len(pairs)
            floor = rt.settings.match_requirement_floor
            for i, (_, proof, _) in enumerate(pairs):
                similarity = cosine(vectors[i], vectors[half + i]) if proof else 0.0
                shares.append(max(0.0, min(1.0, similarity / floor)))
    if not shares:
        for criterion, proof, _ in pairs:
            wanted = {w for w in criterion.casefold().split() if len(w) > 1}
            found = set(proof.casefold().split())
            shares.append(len(wanted & found) / len(wanted) if wanted else 0.0)
    total = sum(p[2] for p in pairs)
    score = sum(s * p[2] for s, p in zip(shares, pairs, strict=True)) / total if total else 0.0
    return {
        "score": round(score, 4),
        "criteria": [
            {"criterion": p[0], "weight": p[2], "share": round(s, 3)}
            for s, p in zip(shares, pairs, strict=True)
        ],
        "method": method,
    }
