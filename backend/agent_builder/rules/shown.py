#
# The path that breaks a rule, ready to be shown on the graph: what to say at the step where it goes
# wrong, and at the one other step that explains it (what should have come first, what was left out).
#

from __future__ import annotations

from collections import deque
from typing import Any, Optional

from mocks.tools import TOOLS

from ..graph import successors
from ..schema import AgentConfig, Atom, Edge, Node, Rule
from .graph import GraphResult

# Rule type -> what the step where it breaks says, and what the other one says.
SAYS = {
    "before": ("This comes too early", "This has to come first"),
    "never_after": ("This must not follow", "After this"),
    "max_retries": ("Once too often", None),
    "leads_to": ("The call ends here", "This was left out"),
    "always_reachable": ("No way on from here", "This can't be reached"),
}


def how_it_breaks(rule: Rule, config: AgentConfig, result: GraphResult) -> Optional[dict[str, Any]]:
    """None when nothing breaks it. `other` is None when no second step says more."""
    walked = [config.node_by_id(p["id"]) for p in result.path if p["kind"] == "step"]
    if result.status != "not_enforced" or not walked or None in walked:
        return None
    here, there = SAYS[rule.type]
    end = walked[-1]
    other = None
    if rule.type == "never_after":
        other = _first_done(rule.a, config, result.path)
    elif there:
        wanted = rule.b if rule.type == "leads_to" else rule.a
        other = _nearest(wanted, config, end, {n.id for n in walked})
        if rule.type == "leads_to":  # Left out where it could have happened, if the call was there.
            other = next((n for n in reversed(walked) if any(_can_happen_in(a, n) for a in wanted)), other)
    if other is None or other.id == end.id:
        return {"step_id": end.id, "says": here, "other": None}
    return {"step_id": end.id, "says": here, "other": {"step_id": other.id, "says": there}}


def _nearest(atoms: list[Atom], config: AgentConfig, start: Node, walked: set[str]) -> Optional[Node]:
    """The closest step after `start` where one of these can happen, else the first of the agent. Not one on the path."""
    fits = [n for n in config.nodes if n.id not in walked and any(_can_happen_in(a, n) for a in atoms)]
    names = {n.name: n for n in fits}
    after = successors(config, include_global=False)
    queue, seen = deque([start.name]), {start.name}
    while queue:
        name = queue.popleft()
        if name in names:
            return names[name]
        for nxt in after.get(name, ()):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return fits[0] if fits else None


def _can_happen_in(atom: Atom, node: Node) -> bool:
    if atom.kind == "step":
        return node.id == atom.ref
    if atom.kind in ("transition", "field"):
        return any(_edge_does(atom, e) for e in node.edges)
    return any(_tool_does(atom, t) for t in node.tools)


def _edge_does(atom: Atom, edge: Edge) -> bool:
    return edge.id == atom.ref if atom.kind == "transition" else atom.ref in edge.properties


def _tool_does(atom: Atom, name: str, ok: Optional[bool] = None) -> bool:
    if atom.kind == "side_effect":
        return ok is not False and name in TOOLS and TOOLS[name].side_effect == atom.ref
    if ok is not None and atom.kind == ("tool_failed" if ok else "tool_ok"):
        return False
    return atom.ref == name


def _first_done(atoms: list[Atom], config: AgentConfig, path: list[dict]) -> Optional[Node]:
    """The step of the path where the first of these happened."""
    edges = {e.id: e for e in [*config.global_edges, *(e for n in config.nodes for e in n.edges)]}
    at = None
    for p in path:
        if p["kind"] == "step":
            at = p["id"]
        for atom in atoms:
            if atom.kind == "step":
                done = p["kind"] == "step" and p["id"] == atom.ref
            elif atom.kind in ("transition", "field"):
                done = p["kind"] == "transition" and _edge_does(atom, edges[p["id"]])
            else:
                done = p["kind"] == "tool" and _tool_does(atom, p["name"], p["ok"])
            if done:
                return config.node_by_id(at)
    return None
