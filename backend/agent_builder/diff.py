#
# Structural diff of two agents, keyed by step and transition ids.
#
#   d = diff(a, b)      # pure; a and b are AgentConfig or dicts (ids assigned if missing)
#
# Shape (every list may be empty; `empty` is true when nothing changed):
#
#   {
#     "empty": bool,
#     "agent": {field: {"from": x, "to": y}},           # name, initial_node, persona, voice_id, model, meta
#     "steps": {
#       "added":   [{"id", "name"}],
#       "removed": [{"id", "name"}],
#       "renamed": [{"id", "from", "to"}],
#       "changed": [{"id", "name", "fields": [...]}],   # task_messages, role_message, tools, end, meta, ...
#     },
#     "transitions": {                                  # step transitions
#       "added":   [{"id", "step", "function", "target"}],
#       "removed": [{"id", "step", "function", "target"}],
#       "changed": [{"id", "step", "function", "fields": [...],
#                    "retargeted": {"from", "to"} | None, "moved": {"from", "to"} | None}],
#     },
#     "globals": {...same as transitions, without "step" and "moved"...},
#     "inputs":  {"added": [name], "removed": [name], "changed": [name]},
#     "guidelines": {"added": [{"id", "text"}], "removed": [...], "changed": [...]},
#     "rules":      {...same: the checks under the guidelines...},
#   }
#
# Identity is the id, so a renamed step is one `renamed` entry, not a remove plus an add.
# A transition's target is compared as the target STEP (resolved to its id), so renaming
# a step does not report every transition into it as retargeted; pointing a transition at
# a different step does; `initial_node` is compared the same way. `fields` name the
# top-level keys that changed.
#
# A repeated id (a copied step that kept its id: an error, but a draft may hold it) is
# keyed as "<id>#2", "#3", ... so the copy shows as added instead of vanishing.
#

from __future__ import annotations

import json
from typing import Any, Optional, Union

from .schema import AgentConfig, Edge

AGENT_FIELDS = ("name", "initial_node", "persona", "voice_id", "model", "meta")


def _same(x: Any, y: Any) -> bool:
    """Strict JSON equality: True and 1 (or 1.0) differ, as they do in the stored JSON."""
    return json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True)


def _unique_key(seen: dict, id_: str) -> str:
    """`id_`, or `id_#k` for its k-th repeat."""
    seen[id_] = seen.get(id_, 0) + 1
    return id_ if seen[id_] == 1 else f"{id_}#{seen[id_]}"


def _start_key(config: AgentConfig) -> str:
    node = config.node(config.initial_node)
    return node.id if node is not None else f"name:{config.initial_node}"


def _cfg(x: Union[AgentConfig, dict]) -> AgentConfig:
    return x if isinstance(x, AgentConfig) else AgentConfig.from_dict(x)


def _target_key(config: AgentConfig, edge: Edge) -> str:
    node = config.node(edge.target)
    return node.id if node is not None else f"name:{edge.target}"


def _edge_fields(a_cfg: AgentConfig, a: Edge, b_cfg: AgentConfig, b: Edge) -> list[str]:
    da, db = a.model_dump(mode="json"), b.model_dump(mode="json")
    fields = [k for k in da if k not in ("id", "target") and not _same(da[k], db[k])]
    if _target_key(a_cfg, a) != _target_key(b_cfg, b):
        fields.append("target")
    return fields


def _edge_ref(key: str, edge: Edge, step: Optional[str]) -> dict:
    step_part = {"step": step} if step is not None else {}
    return {"id": key, **step_part, "function": edge.function, "target": edge.target}


def _diff_edges(
    a_cfg: AgentConfig,
    a_edges: dict[str, tuple[Edge, Optional[str], Optional[str]]],
    b_cfg: AgentConfig,
    b_edges: dict[str, tuple[Edge, Optional[str], Optional[str]]],
    *,
    with_step: bool,
) -> dict:
    added = [_edge_ref(i, e, s if with_step else None) for i, (e, s, _) in b_edges.items() if i not in a_edges]
    removed = [_edge_ref(i, e, s if with_step else None) for i, (e, s, _) in a_edges.items() if i not in b_edges]
    changed = []
    for i, (b, b_step, b_owner) in b_edges.items():
        if i not in a_edges:
            continue
        a, a_step, a_owner = a_edges[i]
        fields = _edge_fields(a_cfg, a, b_cfg, b)
        # Moved = owned by a different step (by id): renaming the owner is not a move.
        moved = with_step and a_owner != b_owner
        if not fields and not moved:
            continue
        entry: dict[str, Any] = {"id": i, "function": b.function, "fields": fields}
        if with_step:
            entry["step"] = b_step
            entry["moved"] = {"from": a_step, "to": b_step} if moved else None
            if moved:
                entry["fields"] = fields + ["step"]
        entry["retargeted"] = {"from": a.target, "to": b.target} if "target" in fields else None
        changed.append(entry)
    return {"added": added, "removed": removed, "changed": changed}


def _step_edges(config: AgentConfig) -> dict[str, tuple[Edge, Optional[str], Optional[str]]]:
    """transition id -> (edge, owning step name, owning step id)."""
    seen: dict[str, int] = {}
    return {_unique_key(seen, e.id): (e, n.name, n.id) for n in config.nodes for e in n.edges}


def _global_edges(config: AgentConfig) -> dict[str, tuple[Edge, Optional[str], Optional[str]]]:
    seen: dict[str, int] = {}
    return {_unique_key(seen, e.id): (e, None, None) for e in config.global_edges}


def _diff_lines(a: list, b: list) -> dict:
    """Guidelines or rules, by id. A line's checks are not part of the line here: they are the rules."""
    old, new = ({x.id: x for x in items} for items in (a, b))

    def own(x) -> dict:
        return x.model_dump(mode="json", exclude={"checks"})

    def refs(items) -> list[dict]:
        return [{"id": x.id, "text": x.text} for x in items]

    return {
        "added": refs(x for i, x in new.items() if i not in old),
        "removed": refs(x for i, x in old.items() if i not in new),
        "changed": refs(x for i, x in new.items() if i in old and not _same(own(old[i]), own(x))),
    }


def diff(a: Union[AgentConfig, dict], b: Union[AgentConfig, dict]) -> dict:
    """What changed from agent `a` to agent `b`, keyed by ids. Pure."""
    a_cfg, b_cfg = _cfg(a), _cfg(b)
    da, db = a_cfg.model_dump(mode="json"), b_cfg.model_dump(mode="json")

    agent = {f: {"from": da[f], "to": db[f]} for f in AGENT_FIELDS if not _same(da[f], db[f])}
    # Like a target, the start step is compared as a step: renaming it is not a new start,
    # and the same name now naming another step (two steps swapped names) is.
    if _start_key(a_cfg) == _start_key(b_cfg):
        agent.pop("initial_node", None)
    else:
        agent["initial_node"] = {"from": da["initial_node"], "to": db["initial_node"]}

    seen_a: dict[str, int] = {}
    seen_b: dict[str, int] = {}
    a_steps = {_unique_key(seen_a, n.id): n for n in a_cfg.nodes}
    b_steps = {_unique_key(seen_b, n.id): n for n in b_cfg.nodes}
    steps: dict[str, list] = {"added": [], "removed": [], "renamed": [], "changed": []}
    for i, n in b_steps.items():
        if i not in a_steps:
            steps["added"].append({"id": i, "name": n.name})
            continue
        old = a_steps[i]
        if old.name != n.name:
            steps["renamed"].append({"id": i, "from": old.name, "to": n.name})
        po = old.model_dump(mode="json", exclude={"id", "name", "edges"})
        pn = n.model_dump(mode="json", exclude={"id", "name", "edges"})
        fields = [k for k in pn if not _same(po[k], pn[k])]
        if fields:
            steps["changed"].append({"id": i, "name": n.name, "fields": fields})
    steps["removed"] = [{"id": i, "name": n.name} for i, n in a_steps.items() if i not in b_steps]

    transitions = _diff_edges(a_cfg, _step_edges(a_cfg), b_cfg, _step_edges(b_cfg), with_step=True)
    globals_ = _diff_edges(a_cfg, _global_edges(a_cfg), b_cfg, _global_edges(b_cfg), with_step=False)

    a_inputs = {i.name: i.model_dump(mode="json") for i in a_cfg.inputs}
    b_inputs = {i.name: i.model_dump(mode="json") for i in b_cfg.inputs}
    inputs = {
        "added": [n for n in b_inputs if n not in a_inputs],
        "removed": [n for n in a_inputs if n not in b_inputs],
        "changed": [n for n in b_inputs if n in a_inputs and not _same(a_inputs[n], b_inputs[n])],
    }

    guidelines = _diff_lines(a_cfg.guidelines, b_cfg.guidelines)
    rules = _diff_lines(a_cfg.rules, b_cfg.rules)

    sections = [steps, transitions, globals_, inputs, guidelines, rules]
    empty = not agent and not any(v for s in sections for v in s.values())
    return {
        "empty": empty,
        "agent": agent,
        "steps": steps,
        "transitions": transitions,
        "globals": globals_,
        "inputs": inputs,
        "guidelines": guidelines,
        "rules": rules,
    }
