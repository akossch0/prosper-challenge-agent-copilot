#
# The checks under an agent's guideline lines, on its graph and over its stored production calls.
#
#   guideline_lines(session, "clinic_scheduler", "draft")   # every line with its checks and their results (the API)
#   over_calls(session, agent_id, rules)                    # {rule id: {checked, triggered, kept, violated, ...}}
#
# Each call is judged against the version it ran on: events name steps, rules name step ids, and
# the version ties the two together.
#
# A `leads_to` rule about good endings is judged on calls that end there: that is what a graph can
# enforce, since nobody can be kept from hanging up. The same thing left undone in calls that ended
# another way is counted next to it, as `outside`, so one line never hides half of what went wrong
# behind "enforced".
#
# When some versions' calls broke a rule and others' didn't, only the first are counted, as in a
# finding: twenty good calls on the version before don't make a problem smaller.
#

from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional

from sqlmodel import Session, select

from agent_builder.rules import GraphResult, check_graph, check_trace, drawn, how_it_breaks
from agent_builder.schema import AgentConfig, Rule

from . import store, trace
from .models import Call, Event

# The event types rules talk about. Turns are most of a call and never matter here.
RULE_EVENTS = ("step_entered", "transition", "tool_call", "tool_result", "side_effect")


def ended(call: Call) -> dict | None:
    return {"outcome": call.outcome, "end_step": call.end_step} if call.outcome else None


def over_calls(session: Session, agent_id: str, rules: list[Rule], *, source: str = "mock_production") -> dict:
    """What each rule finds in the agent's stored calls."""
    rules = [r for r in rules if r.type != "always_reachable"]
    if not rules:
        return {}
    calls = session.exec(
        select(Call).where(Call.agent_id == agent_id, Call.source == source, Call.version_number.is_not(None))
    ).all()
    events: dict[str, list[dict]] = defaultdict(list)
    for ev in session.exec(
        select(Event)
        .join(Call, Call.id == Event.call_id)
        .where(Call.agent_id == agent_id, Call.source == source, Event.type.in_(RULE_EVENTS))
        .order_by(Event.call_id, Event.seq)
    ).all():
        events[ev.call_id].append(trace.from_event(ev))
    versions: dict[int, AgentConfig] = {}
    found_on: dict[str, dict[int, dict]] = {r.id: {} for r in rules}
    for call in sorted(calls, key=lambda c: c.id):
        number = call.version_number
        if number not in versions:
            versions[number] = AgentConfig.from_dict(store.get_version(session, agent_id, number).config)
        for rule in rules:
            row = found_on[rule.id].setdefault(number, _nothing_yet(rule))
            row["checked"] += 1
            found = check_trace(rule, events[call.id], versions[number], ended(call))
            if row["outside"] is not None and found.status == "not_triggered":
                anyhow = rule.model_copy(update={"endings": "any"})
                _count(row["outside"], call, check_trace(anyhow, events[call.id], versions[number], ended(call)))
            else:
                _count(row, call, found)
    return {r.id: {**_together(r, found_on[r.id]), "all_calls": len(calls)} for r in rules}


def _together(rule: Rule, by_version: dict[int, dict]) -> dict:
    """One count over the versions whose calls broke the rule, or over all of them when none did."""
    broke = [v for v, row in by_version.items() if _all_violations(row)]
    counted = sorted(broke or by_version)
    out = _nothing_yet(rule)
    for version in counted:
        for into, row in ((out, by_version[version]), (out["outside"], by_version[version]["outside"])):
            for key in into or ():
                if key != "outside":
                    into[key] += row[key]
    for side in filter(None, (out, out["outside"])):
        side["violations"].sort(key=lambda v: v["call_id"])
    return {**out, "versions": counted, "other_versions": sorted(set(by_version) - set(counted))}


def _nothing_yet(rule: Rule) -> dict:
    def counts() -> dict:
        return {"triggered": 0, "kept": 0, "violated": 0, "violations": []}

    split = rule.type == "leads_to" and rule.endings == "good"
    return {"checked": 0, **counts(), "not_checkable": 0, "outside": counts() if split else None}


def _count(row: dict, call: Call, found: Any) -> None:
    if found.status in ("kept", "violated"):
        row["triggered"] += 1
        row[found.status] += 1
    elif found.status == "not_checkable" and "not_checkable" in row:
        row["not_checkable"] += 1
    if found.status == "violated":
        row["violations"].append({"call_id": call.id, "seq": found.seq, "reason": found.reason})


# ---- lines with their checks -----------------------------------------------------------------


def results(
    session: Session, agent_id: str, config: AgentConfig, rules: list[Rule], *, calls: bool = True
) -> list[dict[str, Any]]:
    """Each rule with its graph result on `config`, what the stored calls show, and both in one sentence."""
    graph = {r.id: check_graph(r, config) for r in rules}
    checkable = [r for r in rules if graph[r.id].status in ("enforced", "not_enforced")]
    found = over_calls(session, agent_id, checkable) if calls else {}
    return [
        {
            "rule": r.model_dump(mode="json"),
            "graph": graph[r.id].model_dump(mode="json"),
            "calls": found.get(r.id),
            "summary": sentence(r, config, graph[r.id], found.get(r.id)),
            "answers": answers(r, config, graph[r.id], found.get(r.id)),
            "path": drawn(r, config),
            "breaks": how_it_breaks(r, config, graph[r.id]),
        }
        for r in rules
    ]


def guideline_lines(session: Session, agent_id: str, ref: str | int = "draft") -> list[dict[str, Any]]:
    config = AgentConfig.from_dict(store.config_at(session, agent_id, ref))
    return lines_of(session, agent_id, config)


def lines_of(session: Session, agent_id: str, config: AgentConfig, *, calls: bool = True) -> list[dict[str, Any]]:
    """`calls`: with what the stored calls show, which takes longer."""
    checks = {c["rule"]["id"]: c for c in results(session, agent_id, config, config.rules, calls=calls)}
    out = []
    for line in config.guidelines:
        mine = [checks[r.id] for r in line.checks]
        broken = {v["call_id"] for c in mine if c["calls"] for v in _all_violations(c["calls"])}
        out.append(
            {
                "id": line.id,
                "text": line.text,
                "status": _worst([c["graph"]["status"] for c in mine]),
                "summary": " ".join(c["summary"] for c in mine) or "Can't be checked yet.",
                "broken_calls": sorted(broken),
                "checks": mine,
                **_led_to(config, line.id),
            }
        )
    return out


def would_break(now: AgentConfig, then: AgentConfig) -> list[dict]:
    """Checks that hold on the agent as it is and would not on an older one, also those the older one lacks."""
    out = []
    for rule in now.rules:
        before, after = check_graph(rule, now), check_graph(rule, then)
        if before.status == "enforced" and after.status != "enforced":
            out.append({"id": rule.id, "text": rule.text, "reason": after.reason})
    return out


def newly_broken(before: AgentConfig, after: AgentConfig) -> list[dict]:
    """The guidelines of `after` it breaks and `before` didn't. One that was broken already, or was taken out, is not news."""
    before = before.model_copy(update={"guidelines": after.guidelines})
    reasons = {b["id"]: b["reason"] for b in would_break(before, after)}
    broken = [(line, next((reasons[r.id] for r in line.checks if r.id in reasons), None)) for line in after.guidelines]
    return [{"id": line.id, "text": line.text, "reason": reason} for line, reason in broken if reason is not None]


def _led_to(config: AgentConfig, line_id: str) -> dict:
    """What was built for a line (`meta.guideline_ids`, written by the copilot's ops), and whether anything was."""

    def mine(item: Any) -> bool:
        return line_id in (item.meta.get("guideline_ids") or [])

    edges = [*(e for n in config.nodes for e in n.edges), *config.global_edges]
    produced = {
        "step_ids": [n.id for n in config.nodes if mine(n)],
        "transition_ids": [e.id for e in edges if mine(e)],
        "persona": mine(config),
    }
    has_checks = any(g.id == line_id and g.checks for g in config.guidelines)
    return {"produced": produced, "covered": has_checks or any(produced.values())}


def _all_violations(calls: dict) -> list[dict]:
    return [*calls["violations"], *((calls["outside"] or {}).get("violations") or [])]


def _worst(statuses: list[str]) -> Optional[str]:
    """What the line shows: its weakest check. None for a line no code checks."""
    order = ("broken", "not_checkable", "not_enforced", "enforced")
    return min(statuses, key=order.index) if statuses else None


def sentence(rule: Rule, config: AgentConfig, graph: GraphResult, calls: Optional[dict]) -> str:
    """Both answers in one text."""
    said = answers(rule, config, graph, calls)
    return " ".join(filter(None, (said["graph"], said["calls"])))


def answers(rule: Rule, config: AgentConfig, graph: GraphResult, calls: Optional[dict]) -> dict[str, Optional[str]]:
    """Can it go wrong, and did it? "Every path through the agent keeps it, for calls that end in confirm. 3 of the 18 such calls broke it, and 3 of 4 that
    ended another way." """
    ends = [n.name for n in config.nodes if n.id in rule.good_endings]
    split = rule.type == "leads_to" and rule.endings == "good" and ends
    scope = f", for calls that end in {' or '.join(ends)}" if split else ""
    first = {
        "enforced": f"Every path through the agent keeps it{scope}.",
        "not_enforced": f"Some paths through the agent break it{scope}.",
        "not_checkable": "Can't be checked yet.",
        "broken": "Not checked: it names something that was deleted.",
    }[graph.status]
    if calls is None:
        return {"graph": first, "calls": None}
    if not calls["triggered"] and not (calls["outside"] or {}).get("triggered"):
        return {"graph": first, "calls": "No stored call shows it either way."}
    count = calls["triggered"]
    which = "such calls" if split else f"calls{on_versions(calls)} it applies to"
    second = (
        f"{calls['violated']} of the {count} {which} broke it" if calls["violated"] else f"All {count} {which} kept it"
    )
    outside = calls["outside"]
    if outside and outside["violated"]:
        second += f", {'and' if calls['violated'] else 'but'} {outside['violated']} of {outside['triggered']} that ended another way"
        second += "" if calls["violated"] else " broke it"
    return {"graph": first, "calls": f"{second}{on_versions(calls) if split else ''}."}


def on_versions(calls: dict) -> str:
    """Which versions a count is about, when it leaves some out."""
    if not calls["other_versions"]:
        return ""
    return f" on {name_versions(calls['versions'])}"


def name_versions(numbers: list[int]) -> str:
    """ "version 3", "versions 1, 2 and 4" """
    *most, last = map(str, numbers)
    return f"versions {', '.join(most)} and {last}" if most else f"version {last}"
