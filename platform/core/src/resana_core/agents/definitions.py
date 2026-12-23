"""Agent definitions: Core's built-in agents (YAML files next to this module) and the ``agents``
section of product manifests.

A definition says what an agent is for, which tools it may use (globs on namespaced tool names),
its default autonomy, budgets and model route, and who executes it: Core's runtime
(``executor: core``) or the product itself (``executor: product``; Ahanroba and Niroo register their
runs, ledger and approvals here and keep their own loop).

A playbook is a task the agent knows: a prompt for the model, fixed ``steps`` (tool calls whose
arguments may name the run's inputs as ``{name}``), or both. Fixed steps run first, through the
same gateway, policy and approvals as the model's calls; with a prompt the model then carries on
from their results, without one the run ends when the steps are done (rules decide, models
suggest).
"""

import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

from resana_core.agents.policy import AUTONOMY_MODES
from resana_core.registry import Registry

BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"


PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render(value: Any, inputs: dict[str, Any]) -> Any:
    """``{name}`` replaced by the run's input; a value that is only a placeholder keeps its type."""
    if isinstance(value, str):
        whole = PLACEHOLDER.fullmatch(value)
        if whole:
            return inputs.get(whole.group(1), "")
        return PLACEHOLDER.sub(lambda m: str(inputs.get(m.group(1), "")), value)
    if isinstance(value, dict):
        return {k: render(v, inputs) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, inputs) for v in value]
    return value


@dataclass(frozen=True, slots=True)
class PlanStep:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Playbook:
    id: str
    title: dict[str, str]
    prompt: str
    inputs: tuple[str, ...] = ()
    steps: tuple[PlanStep, ...] = ()


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    id: str
    product: str
    name: dict[str, str]
    description: dict[str, str] = field(default_factory=dict)
    instructions: str = ""
    tools: tuple[str, ...] = ()
    autonomy: str | None = None
    route: str = "smart"
    budget: dict[str, float] = field(default_factory=dict)
    executor: str = "core"
    playbooks: tuple[Playbook, ...] = ()

    def allows_tool(self, name: str) -> bool:
        return any(fnmatchcase(name, pattern) for pattern in self.tools)

    def playbook(self, playbook_id: str | None) -> Playbook | None:
        return next((p for p in self.playbooks if p.id == playbook_id), None)

    def public(self, locale: str = "en") -> dict[str, Any]:
        return {
            "id": self.id,
            "product": self.product,
            "name": self.name.get(locale) or self.name.get("en") or self.id,
            "description": self.description.get(locale) or self.description.get("en") or "",
            "executor": self.executor,
            "autonomy": self.autonomy,
            "tools": list(self.tools),
            "playbooks": [
                {
                    "id": p.id,
                    "title": p.title.get(locale) or p.title.get("en") or p.id,
                    "inputs": list(p.inputs),
                    "steps": [s.tool for s in p.steps],
                }
                for p in self.playbooks
            ],
        }


def parse(raw: dict[str, Any], *, product: str) -> AgentDefinition:
    local = str(raw["id"])
    agent_id = local if "." in local else f"{product}.{local}"
    if not agent_id.startswith(f"{product}.") and product != "core":
        raise ValueError(f"agent {agent_id} must be named {product}.<name>")
    autonomy = raw.get("autonomy")
    if autonomy is not None and autonomy not in AUTONOMY_MODES:
        raise ValueError(f"agent {agent_id}: unknown autonomy {autonomy}")
    name = raw.get("name") or {"en": agent_id}
    return AgentDefinition(
        id=agent_id,
        product=product,
        name=name if isinstance(name, dict) else {"en": str(name)},
        description=dict(raw.get("description") or {}),
        instructions=str(raw.get("instructions") or ""),
        tools=tuple(str(t) for t in raw.get("tools") or ()),
        autonomy=autonomy,
        route=str(raw.get("route") or "smart"),
        budget={k: float(v) for k, v in (raw.get("budget") or {}).items()},
        executor=str(raw.get("executor") or "core"),
        playbooks=tuple(
            Playbook(
                id=str(p["id"]),
                title=dict(p.get("title") or {"en": str(p["id"])}),
                prompt=str(p.get("prompt") or ""),
                inputs=tuple(str(i) for i in p.get("inputs") or ()),
                steps=tuple(_step(agent_id, raw_step) for raw_step in p.get("steps") or ()),
            )
            for p in raw.get("playbooks") or ()
        ),
    )


def _step(agent_id: str, raw: dict[str, Any]) -> PlanStep:
    tool = str(raw["tool"])
    if "." not in tool:
        raise ValueError(f"agent {agent_id}: step tool {tool} must be named <product>.<tool>")
    arguments = raw.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise TypeError(f"agent {agent_id}: arguments of {tool} must be a mapping")
    return PlanStep(tool=tool, arguments=dict(arguments), reason=str(raw.get("reason") or ""))


def load_builtin(extra_dir: str | None = None) -> dict[str, AgentDefinition]:
    out: dict[str, AgentDefinition] = {}
    for directory in [BUILTIN_DIR, *([Path(extra_dir)] if extra_dir else [])]:
        for path in sorted(directory.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            definition = parse(raw, product=str(raw.get("product") or "core"))
            out[definition.id] = definition
    return out


class Definitions:
    """Built-in definitions plus those of active product manifests (read through the registry)."""

    def __init__(self, extra_dir: str | None = None) -> None:
        self.builtin = load_builtin(extra_dir)

    def all(self, registry: Registry) -> dict[str, AgentDefinition]:
        out = dict(self.builtin)
        for entry in registry.products.values():
            for raw in entry.agents:
                try:
                    definition = parse(raw, product=entry.id)
                except KeyError, ValueError, TypeError:
                    continue
                out[definition.id] = definition
        return out

    def get(self, registry: Registry, agent_id: str) -> AgentDefinition | None:
        return self.all(registry).get(agent_id)

    def for_product_agent(self, registry: Registry, agent_id: str, product: str) -> AgentDefinition:
        """A product may register runs of agents its manifest does not list; they run there."""
        known = self.get(registry, agent_id)
        if known is not None:
            return known
        return AgentDefinition(
            id=agent_id, product=product, name={"en": agent_id}, executor="product"
        )
