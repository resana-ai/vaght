"""``POST /platform/v1/match/score`` in the three shapes products send, on the running Core.

Without an OpenRouter key the scores are lexical; with one, embeddings may add evidence, so the
assertions hold either way.
"""

import pytest
from harness import Core, new_org, sign_up

pytestmark = pytest.mark.integration


async def _org(core: Core) -> str:
    person = await sign_up(core, "Match Owner")
    return await new_org(core, person, "Match Owner Co")


async def test_ahanroba_requirements_get_evidence_and_missing_must_haves(core: Core) -> None:
    org = await _org(core)
    token = await core.service_token("ahanroba-api")
    response = await core.http.post(
        "/platform/v1/match/score",
        json={
            "requirements": {
                "must_have": ["5+ years of experience", "Python", "Rust"],
                "nice_to_have": ["Docker"],
            },
            "candidate": {
                "headline": "Backend engineer",
                "skills": ["python", "docker", "PostgreSQL"],
                "experience_years": 6,
            },
        },
        headers={"Authorization": f"Bearer {token}", "X-Resana-Org": org},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    by_requirement = {e["requirement"]: e for e in body["evidence"]}
    assert by_requirement["5+ years of experience"]["field"] == "experience_years"
    assert by_requirement["Python"] == {
        "requirement": "Python",
        "field": "skills",
        "value": by_requirement["Python"]["value"],
        "similarity": 1.0,
    }
    assert by_requirement["Docker"]["field"] == "skills"
    assert "Rust" in body["missing"] or "Rust" in by_requirement
    assert 0 < body["score"] <= 1
    assert body["model"] == "lexicon" or body["model"].startswith("embeddings:")


async def test_niroo_criteria_are_weighted_by_their_own_evidence(core: Core) -> None:
    org = await _org(core)
    token = await core.service_token("niroo-api")
    response = await core.http.post(
        "/platform/v1/match/score",
        json={
            "criteria": [
                {
                    "criterion": "Python backend",
                    "weight": 2,
                    "evidence": "Five years building Python backend services",
                },
                {"criterion": "Speaks Persian", "weight": 1, "evidence": ""},
            ],
            "tenant": org,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    first, second = body["criteria"]
    assert first["share"] > 0
    assert second["share"] == 0  # no evidence, no credit
    assert 0 < body["score"] < 1


async def test_kadr_criteria_are_scored_against_the_resume_text(core: Core) -> None:
    org = await _org(core)
    token = await core.service_token("kadr")
    auth = {"Authorization": f"Bearer {token}", "X-Resana-Org": org}
    response = await core.http.post(
        "/platform/v1/match/score",
        json={
            "criteria": [
                {"criterion_id": "c1", "text": "Python developer", "weight": 1},
                {"criterion_id": "c2", "text": "Forklift licence", "weight": 1},
            ],
            "text": "I am a Python developer.\nI build web services every day.",
        },
        headers=auth,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    explained = {e["criterion_id"]: e for e in body["explanation"]}
    assert explained["c1"]["share"] > explained["c2"]["share"]
    assert "Python" in (explained["c1"]["closest_text"] or "")

    empty = await core.http.post(
        "/platform/v1/match/score",
        json={"criteria": [{"criterion_id": "c1", "text": "Python", "weight": 1}]},
        headers=auth,
    )
    assert empty.status_code == 422
