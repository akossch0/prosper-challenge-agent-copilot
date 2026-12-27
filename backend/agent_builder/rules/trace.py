#
# Did one call break a rule? Walks the call's recorded events in order.
#
#   events   flat call messages ({"type": "prosper.transition", "seq", "step", ...}), live or from
#            app.trace.load_trace
#   config   the agent the call ran on: events name steps, rules name step ids
#   ended    {"outcome", "end_step"}, or None while the call runs
#

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

from mocks.tools import tool_succeeded

from ..schema import AgentConfig, Atom, Rule
from .refs import describe, exists, incomplete

Key = tuple[str, str]  # (atom kind, ref)


class TraceResult(BaseModel):
    # pending: the call is still going and could still go either way.
    status: Literal["kept", "violated", "not_triggered", "pending", "not_checkable"]
    seq: Optional[int] = None  # the event that shows it
    reason: str = ""


def happenings(events: list[dict], config: AgentConfig) -> list[tuple[int, set[Key]]]:
    """(seq, the atoms that happened at that event), for the events rules talk about."""
    step_ids = {n.name: n.id for n in config.nodes}
    out: list[tuple[int, set[Key]]] = []
    for e in events:
        kind = str(e.get("type", "")).removeprefix("prosper.")
        found: set[Key] = set()
        if kind == "step_entered":
            found = {("step", step_ids.get(e.get("step"), ""))}
        elif kind == "transition":
            found = {("transition", _transition_id(e, config))}
            found |= {("field", k) for k, v in (e.get("fields") or {}).items() if v not in (None, "")}
        elif kind == "tool_call":
            found = {("tool_called", e["tool"])}
        elif kind == "tool_result":
            found = {("tool_ok" if tool_succeeded(e["tool"], e.get("result")) else "tool_failed", e["tool"])}
        elif kind == "side_effect":
            found = {("side_effect", str(e.get("kind")))}
        if found:
            out.append((e.get("seq") or 0, found))
    return out


def _transition_id(e: dict, config: AgentConfig) -> str:
    if e.get("transition_id"):
        return e["transition_id"]
    node = config.node(e.get("from") or "")
    edges = config.global_edges if e.get("global") else (node.edges if node else [])
    return next((x.id for x in edges if x.function == e.get("function")), "")


def check_trace(rule: Rule, events: list[dict], config: AgentConfig, ended: Optional[dict]) -> TraceResult:
    if incomplete(rule):
        return TraceResult(status="not_checkable", reason=f"The rule is incomplete: {incomplete(rule)}")
    if rule.type == "always_reachable":
        return TraceResult(status="not_checkable", reason="One call cannot show what was reachable.")
    # A call from another version may have run without the step a rule is about. It can't be blamed for that.
    groups = [rule.a, rule.b, rule.when] if rule.type == "leads_to" else [rule.a, rule.b]
    for group in groups:
        if group and not any(exists(a, config) for a in group):
            return TraceResult(
                status="not_checkable", reason=f"This call ran on a version without {describe(group, config)}."
            )
    rows = happenings(events, config)
    if rule.type == "before":
        return _before(rule, rows, config)
    if rule.type == "never_after":
        return _never_after(rule, rows, config, ended)
    if rule.type == "max_retries":
        return _max(rule, rows, config, ended)
    return _leads_to(rule, rows, config, ended)


def _hits(rows: list[tuple[int, set[Key]]], atoms: list[Atom]) -> list[int]:
    """Indexes of the rows where any of the atoms happened."""
    keys = {(a.kind, a.ref) for a in atoms}
    return [i for i, (_seq, found) in enumerate(rows) if found & keys]


def _before(rule: Rule, rows, config) -> TraceResult:
    first_b = next(iter(_hits(rows, rule.b)), None)
    if first_b is None:
        return TraceResult(status="not_triggered")
    first_a = next(iter(_hits(rows, rule.a)), None)
    seq = rows[first_b][0]
    if first_a is None or first_a > first_b:
        text = f"{describe(rule.b, config)} came before {describe(rule.a, config)}."
        return TraceResult(status="violated", seq=seq, reason=text[0].upper() + text[1:])
    return TraceResult(status="kept", seq=seq)


def _never_after(rule: Rule, rows, config, ended) -> TraceResult:
    first = next(iter(_hits(rows, rule.a)), None)
    if first is None:
        return TraceResult(status="not_triggered")
    late = next((i for i in _hits(rows, rule.b) if i > first), None)
    if late is not None:
        text = f"{describe(rule.b, config)} came after {describe(rule.a, config)}."
        return TraceResult(status="violated", seq=rows[late][0], reason=text[0].upper() + text[1:])
    return TraceResult(status="kept" if ended else "pending", seq=rows[first][0])


def _max(rule: Rule, rows, config, ended) -> TraceResult:
    hits = _hits(rows, rule.a)
    if len(hits) > rule.max:
        text = f"{describe(rule.a, config)} happened {len(hits)} times, more than {rule.max}."
        return TraceResult(status="violated", seq=rows[hits[rule.max]][0], reason=text[0].upper() + text[1:])
    if not hits:
        return TraceResult(status="not_triggered")
    return TraceResult(status="kept" if ended else "pending", seq=rows[hits[-1]][0])


def _leads_to(rule: Rule, rows, config, ended) -> TraceResult:
    starts = _hits(rows, rule.a)
    if not starts:
        return TraceResult(status="not_triggered")
    last = starts[-1]
    done = next((i for i in _hits(rows, rule.b) if i >= last), None)
    if ended is None:
        return TraceResult(status="pending", seq=rows[last][0])
    if rule.when and not _hits(rows, rule.when):
        return TraceResult(status="not_triggered")
    if rule.endings == "good":
        node = config.node(ended.get("end_step") or "")
        if ended.get("outcome") != "completed" or node is None or node.id not in rule.good_endings:
            return TraceResult(status="not_triggered")
    if done is not None:
        return TraceResult(status="kept", seq=rows[done][0])
    text = f"The call ended after {describe(rule.a, config)}"
    if rule.when:
        text += f" and {describe(rule.when, config)}"
    return TraceResult(status="violated", seq=rows[last][0], reason=f"{text}, without {describe(rule.b, config)}.")
