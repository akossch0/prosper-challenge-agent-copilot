#
# Can any path through the graph break a rule? A breadth-first search over what the runtime
# allows, so the first breaking path found is a shortest one.
#
# In a step the model may:
#   - run any of the step's tools, any number of times, and each may succeed or fail
#   - take any transition whose `requires` have succeeded since the step was entered
#   - take a global transition (not from an end step)
# Nothing else moves a call, so nothing else needs searching. What a caller says is not in the
# graph: every branch counts as possible.
#
# Endings are end steps. A caller can hang up between any two events and no graph prevents it,
# so that is left to the check over calls.
#

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Hashable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from pydantic import BaseModel

from mocks.tools import TOOLS

from ..graph import reachable, successors
from ..schema import AgentConfig, Atom, Edge, Node, Rule
from .refs import describe, incomplete, missing_refs

Key = tuple[str, str]


class GraphResult(BaseModel):
    status: Literal["enforced", "not_enforced", "not_checkable", "broken"]
    reason: str = ""
    # The shortest way to break it, from the start: steps, transitions and tools in order.
    path: list[dict[str, Any]] = []
    never_triggers: bool = False


@dataclass(frozen=True)
class _Move:
    happens: tuple[frozenset[Key], ...]  # one set per event, in order
    path: tuple[dict, ...] = field(compare=False)
    to: str  # step name
    succeeded: Optional[str] = None  # the tool, when the move is a success


def check_graph(rule: Rule, config: AgentConfig) -> GraphResult:
    lacking = incomplete(rule)
    if lacking:
        return GraphResult(status="not_checkable", reason=f"The rule is incomplete: {lacking}")
    gone = missing_refs(rule, config)
    if gone:
        return GraphResult(status="broken", reason=f"It names {', '.join(gone)}, which is gone.")
    names = [n.name for n in config.nodes]
    if config.initial_node not in names or len(set(names)) != len(names):
        return GraphResult(status="not_checkable", reason="The graph needs a start step and unique step names first.")
    if rule.type == "always_reachable":
        return _always_reachable(rule, config)
    return _Search(rule, config).run()


class _Search:
    def __init__(self, rule: Rule, config: AgentConfig):
        self.rule, self.config = rule, config
        self.nodes: dict[str, Node] = {n.name: n for n in config.nodes}
        self.a, self.b, self.when = (_keys(x) for x in (rule.a, rule.b, rule.when))
        self.fields = {ref for kind, ref in self.a | self.b | self.when if kind == "field"}

    def run(self) -> GraphResult:
        rule, config = self.rule, self.config
        if rule.type == "before":
            path = self._find(False, self._after_before, lambda _step, memory: memory == "broken")
            reason = f"{describe(rule.b, config)} can come before {describe(rule.a, config)}."
            triggers = self._can_happen(self.b)
        elif rule.type == "never_after":
            path = self._find(False, self._after_never, lambda _step, memory: memory == "broken")
            reason = f"{describe(rule.b, config)} can still happen after {describe(rule.a, config)}."
            triggers = self._can_happen(self.a)
        elif rule.type == "max_retries":
            path = self._find(0, self._after_max, lambda _step, count: count > rule.max)
            reason = f"{describe(rule.a, config)} can happen more than {rule.max} times."
            triggers = self._can_happen(self.a)
        else:
            path = self._find((False, not rule.when), self._after_leads_to, self._ends_open)
            reason = f"The call can end after {describe(rule.a, config)} without {describe(rule.b, config)}."
            triggers = self._can_happen(self.a) and (not rule.when or self._can_happen(self.when))
        if path is not None:
            return GraphResult(status="not_enforced", reason=reason[0].upper() + reason[1:], path=path)
        return GraphResult(
            status="enforced",
            reason="No path through the graph breaks it."
            if triggers
            else "Nothing in the graph can start it, so there is nothing to break.",
            never_triggers=not triggers,
        )

    # ---- what each rule type remembers along a path ------------------------------------------

    def _after_before(self, memory, happens: frozenset[Key]):
        if memory or happens & self.a:  # True (seen a) or "broken": settled
            return memory or True
        return "broken" if happens & self.b else False

    def _after_never(self, memory, happens: frozenset[Key]):
        if memory and (memory == "broken" or happens & self.b):
            return "broken"
        return bool(memory or happens & self.a)

    def _after_max(self, count: int, happens: frozenset[Key]) -> int:
        return min(count + bool(happens & self.a), self.rule.max + 1)

    def _after_leads_to(self, memory: tuple[bool, bool], happens: frozenset[Key]) -> tuple[bool, bool]:
        waiting, when = memory
        if happens & self.a:
            waiting = True
        if happens & self.b:
            waiting = False
        return waiting, when or bool(happens & self.when)

    def _ends_open(self, step: str, memory: tuple[bool, bool]) -> bool:
        node = self.nodes[step]
        judged = node.end and (self.rule.endings == "any" or node.id in self.rule.good_endings)
        return judged and memory == (True, True)

    # ---- search -------------------------------------------------------------------------------

    def _can_happen(self, keys: set[Key]) -> bool:
        return self._find(False, lambda seen, h: seen or bool(h & keys), lambda _s, seen: seen) is not None

    def _find(
        self, memory: Hashable, after: Callable[[Any, frozenset[Key]], Any], goal: Callable[[str, Any], bool]
    ) -> Optional[list[dict]]:
        """The shortest path from the start to a state `goal` accepts, or None."""
        start = self.nodes[self.config.initial_node]
        state = (start.name, frozenset(), after(memory, frozenset({("step", start.id)})))
        came: dict[tuple, Optional[tuple[tuple, _Move]]] = {state: None}
        queue = deque([state])
        while queue:
            state = queue.popleft()
            step, succeeded, memory = state
            if goal(step, memory):
                return self._path(state, came)
            for move in self._moves(step, succeeded):
                after_move = memory
                for happens in move.happens:
                    after_move = after(after_move, happens)
                if move.succeeded:
                    now = succeeded | {move.succeeded}
                elif move.to != step or any(k == "step" for h in move.happens for k, _ in h):
                    now = frozenset()  # entered a step, maybe the same one again
                else:
                    now = succeeded
                nxt = (move.to, now, after_move)
                if nxt not in came:
                    came[nxt] = (state, move)
                    queue.append(nxt)
        return None

    def _path(self, state: tuple, came: dict) -> list[dict]:
        moves = []
        while came[state] is not None:
            state, move = came[state]
            moves.append(move)
        start = self.nodes[self.config.initial_node]
        out = [{"kind": "step", "id": start.id, "name": start.name}]
        for move in reversed(moves):
            out.extend(move.path)
        return out

    def _moves(self, step: str, succeeded: frozenset[str]) -> Iterator[_Move]:
        node = self.nodes[step]
        waited_for = {t for e in node.edges for t in e.requires}
        for name in dict.fromkeys(node.tools):
            tool = TOOLS.get(name)
            if tool is None:
                continue
            called = frozenset({("tool_called", name)})
            line = {"kind": "tool", "name": name, "step_id": node.id}
            ok = [called, frozenset({("tool_ok", name)})]
            if tool.side_effect:
                ok.append(frozenset({("side_effect", tool.side_effect)}))
            # Only a tool some transition waits for is worth remembering.
            yield _Move(tuple(ok), ({**line, "ok": True},), step, name if name in waited_for else None)
            failed = (called, frozenset({("tool_failed", name)}))
            yield _Move(failed, ({**line, "ok": False},), step)
        if node.end:
            return
        for edge, is_global in [(e, False) for e in node.edges] + [(e, True) for e in self.config.global_edges]:
            if edge.target in self.nodes and set(edge.requires) <= succeeded:
                yield from self._transition(edge, is_global)

    def _transition(self, edge: Edge, is_global: bool) -> Iterator[_Move]:
        target = self.nodes[edge.target]
        path = (
            {"kind": "transition", "id": edge.id, "name": edge.function, "global": is_global},
            {"kind": "step", "id": target.id, "name": target.name},
        )
        mine = self.fields & set(edge.properties)
        required = {("field", f) for f in mine if f in edge.required}
        optional = {("field", f) for f in mine if f not in edge.required}
        entered = frozenset({("step", target.id)})
        # A field the model may leave out is searched both ways.
        for extra in [set(), optional] if optional else [set()]:
            taken = frozenset({("transition", edge.id)} | required | extra)
            yield _Move((taken, entered), path, target.name)


def _keys(atoms: list[Atom]) -> set[Key]:
    return {(a.kind, a.ref) for a in atoms}


def _always_reachable(rule: Rule, config: AgentConfig) -> GraphResult:
    """Every step a call can be in still has a way to one of the targets on the steps' own transitions."""
    own = successors(config, include_global=False)
    by_name = {n.name: n for n in config.nodes}
    targets = {config.node_by_id(a.ref).name for a in rule.a}
    in_use = reachable(successors(config), config.initial_node)
    stuck = {n.name for n in config.nodes if n.name in in_use and not n.end and not reachable(own, n.name) & targets}
    if not stuck:
        return GraphResult(status="enforced", reason="Every step has a way there.")
    # The stuck step closest to the start.
    search = _Search(Rule(type="before", a=[], b=[Atom(kind="step", ref=by_name[s].id) for s in stuck]), config)
    path = search._find(False, search._after_before, lambda _step, memory: memory == "broken") or []
    where = path[-1]["name"] if path else sorted(stuck)[0]
    return GraphResult(
        status="not_enforced",
        reason=f"From {where} there is no way to {' or '.join(sorted(targets))}, apart from the global transitions.",
        path=path,
    )
