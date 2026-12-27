#
# Findings: the guidelines that production calls broke, one per check, and what became of each.
#
#   suggested --investigate--> investigating --a change--> ready_to_review --apply--> watching --20 good calls--> resolved
#       ^                                                         ^                    |  ^  |                      |
#       |                                                         +------- undo -------+  |  |                      |
#       |                                                           (or to suggested)  redo  |                      |
#       +------------------------- "Came back": a new call shows it again -------------------+----------------------+
#
# This is worked out from facts each time somebody looks: its chat, the open change, whether the fix is in the draft,
# and the calls since. A finding that the last run no longer saw is listed as resolved, too, and says "not_found".
#
# On top lies what a person says, "done" (resolved) or "dismissed". Taken back, the facts show again.
#   done        until a call made after that shows it again: "Came back"
#   dismissed   for good
#   either one  until a fix for it is applied: then it is watched
#
# Stored are the facts nobody can work out later: the calls at the last run, which of them count since the fix
# (calls on a version that has the fix, made after it), and what had shown it when a person closed it.
# The calls are checked when somebody presses the button. Nothing is investigated by itself.
#

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session, func, select

from agent_builder.rules import missing_refs, when_broken
from agent_builder.schema import AgentConfig
from app import store, trace
from app.db import iso, utcnow
from app.models import AgentVersion, Call, ChatRun, Event, Finding, FindingsRun, FindingState, Proposal
from app.rule_checks import name_versions

from . import broken, gate, proposals
from .broken import Broken, Case

CLOSED = ("resolved", "dismissed")
# New calls that could have shown it again, before a fixed finding counts as resolved.
ENOUGH_NEW_CALLS = 20
SHOWN_CALLS = 200
KIND = "broken_guideline"


def check_calls(session: Session, agent_id: str) -> FindingsRun:
    """Check the stored production calls against the guidelines and bring the list up to date."""
    draft = AgentConfig.from_dict(store.config_at(session, agent_id, "draft"))
    by_version = cases_of(session, agent_id)
    seen: dict[str, dict[int, Broken]] = {}  # by check, then by version
    configs: dict[int, AgentConfig] = {}
    for version, cases in sorted(by_version.items()):
        config = configs[version] = AgentConfig.from_dict(store.get_version(session, agent_id, version).config)
        config.guidelines = draft.guidelines  # today's checks, on the steps these calls went through
        for found in broken.find(cases, config):
            seen.setdefault(f"{KIND}:{found.rule_id}", {})[version] = found
    known = {f.key: f for f in _rows(session, agent_id)}
    made_at = _made_at(session, agent_id)
    for key, by in seen.items():
        row = known.get(key) or Finding(agent_id=agent_id, key=key, detector=KIND)
        closed = _closed(session, row)
        _update(session, row, _together(by))
        state = _state(session, row)
        state.found, state.of = True, {str(version): f.of for version, f in by.items()}
        shown = {call_id for f in by.values() for call_id, _ in f.calls}
        fix = session.get(Proposal, row.proposal_id) if row.proposal_id else None
        fixed = None
        if fix is not None and row.applied_at is not None:
            could = {
                call_id
                for v, cases in by_version.items()
                for call_id in broken.applies_to(cases, configs[v], row.rule_id) & _through(fix, cases, configs[v])
            }
            versions = _versions_with(session, fix)
            fixed = {i for i, (version, at) in made_at.items() if version in versions and at > row.applied_at}
            row.since_fix = {"calls": len(fixed & (could | shown)), "again": len(fixed & shown)}
            row.came_back = row.came_back or bool(fixed & shown)
        if closed is not None:
            since, before = closed
            new = {i for i in shown - before if made_at[i][1] > since}
            if fixed is not None and proposals.in_agent(session, fix, draft.to_dict()):
                new &= fixed  # on a version without the fix it was to be expected
            if new:
                _say(session, row, "open")
                row.came_back = True
    for key, row in known.items():
        if key not in seen:
            _state(session, row).found = False  # its last calls and their number stay
    session.flush()
    run = FindingsRun(
        agent_id=agent_id, calls=sum(map(len, by_version.values())), versions=sorted(by_version), found=len(seen)
    )
    session.add(run)
    session.flush()
    return run


def cases_of(session: Session, agent_id: str) -> dict[int, list[Case]]:
    """The stored production calls, by the version they ran on."""
    calls = session.exec(
        select(Call)
        .where(Call.agent_id == agent_id, Call.source == "mock_production", Call.version_number.is_not(None))
        .order_by(Call.id)
    ).all()
    events: dict[str, list[dict]] = {c.id: [] for c in calls}
    for ev in session.exec(
        select(Event)
        .join(Call, Call.id == Event.call_id)
        .where(Call.agent_id == agent_id, Call.source == "mock_production")
        .order_by(Event.call_id, Event.seq)
    ).all():
        if ev.call_id in events:
            events[ev.call_id].append(trace.from_event(ev))
    out: dict[int, list[Case]] = {}
    for c in calls:
        if c.outcome:
            out.setdefault(c.version_number, []).append(Case(c.id, c.outcome, c.end_step, events[c.id]))
    return out


def _together(by: dict[int, Broken]) -> Broken:
    """The same check, broken in the calls of one or more versions, the newest first. Its steps are the newest's."""
    newest_first = sorted(by.items(), reverse=True)
    return replace(
        by[max(by)],
        detail=" ".join(f"Version {version}: {f.detail.rstrip('.')}." for version, f in newest_first if f.detail),
        calls=[c for _, f in newest_first for c in f.calls],
        of=sum(f.of for f in by.values()),
    )


def _update(session: Session, row: Finding, found: Broken) -> None:
    calls = [{"call_id": i, "seq": seq} for i, seq in found.calls]
    row.title, row.detail = found.title, found.detail
    row.count, row.of, row.calls = len(calls), found.of, calls[:SHOWN_CALLS]
    row.step_ids, row.transition_ids = found.step_ids, found.transition_ids
    row.guideline_id, row.rule_id = found.guideline_id, found.rule_id
    row.last_seen = utcnow()
    session.add(row)


def _through(fix: Proposal, cases: list[Case], config: AgentConfig) -> set[str]:
    """The calls that entered a step the fix changed. A call that never got there would have gone the same without
    it: a plain cancellation says nothing about moving an appointment, even where one check covers both."""
    before, after = AgentConfig.from_dict(fix.base_config), AgentConfig.from_dict(fix.config)
    names = gate.changed_steps(before, after)
    if names is None:
        return {c.id for c in cases}
    ids = {n.id for n in (*before.nodes, *after.nodes) if n.name in names}
    here = {n.name for n in config.nodes if n.id in ids}  # it may have been renamed since
    return {c.id for c in cases if any(e["type"] == "prosper.step_entered" and e["step"] in here for e in c.events)}


def _versions_with(session: Session, fix: Proposal) -> set[int]:
    """The versions that have the fix in them. One saved after an undo is newer than the fix, and lacks it."""
    versions = session.exec(select(AgentVersion).where(AgentVersion.agent_id == fix.agent_id)).all()
    return {
        v.number
        for v in versions
        if v.draft_revision >= fix.applied_revision and proposals.in_agent(session, fix, store.canonical(v.config))
    }


def _made_at(session: Session, agent_id: str) -> dict[str, tuple[int, datetime]]:
    """The version and the time of every production call."""
    query = select(Call.id, Call.version_number, Call.started_at).where(
        Call.agent_id == agent_id, Call.source == "mock_production", Call.outcome.is_not(None)
    )
    return {call_id: (version, at) for call_id, version, at in session.exec(query).all()}


def name_again(session: Session, agent_id: str) -> None:
    """When the app starts: stored findings get the title they would have now."""
    config = AgentConfig.from_dict(store.config_at(session, agent_id, "draft"))
    rules = {r.id: r for r in config.rules}
    for row in _rows(session, agent_id):
        if row.rule_id in rules and not missing_refs(rules[row.rule_id], config):
            row.title = when_broken(rules[row.rule_id], config)
            session.add(row)
    session.flush()


# ---- its life --------------------------------------------------------------------------------


def get(session: Session, finding_id: str) -> Finding:
    row = session.get(Finding, finding_id)
    if row is None:
        raise store.NotFound(f"finding {finding_id} not found")
    return row


def _rows(session: Session, agent_id: str) -> list[Finding]:
    return session.exec(select(Finding).where(Finding.agent_id == agent_id, Finding.detector == KIND)).all()


def of_chat(session: Session, chat_id: Optional[str]) -> Optional[Finding]:
    return session.exec(select(Finding).where(Finding.chat_id == chat_id)).first() if chat_id else None


def investigated_in(session: Session, finding_id: str, chat_id: str) -> Finding:
    row = get(session, finding_id)
    row.chat_id = chat_id
    session.add(row)
    session.flush()
    return row


def on_applied(session: Session, applied: list[Proposal]) -> list[Finding]:
    """A change made for a finding is in the draft: from now on it is watched, whatever was said about it before. A
    check alone changes nothing a caller could notice."""
    out = []
    for proposal in applied:
        row = of_chat(session, proposal.chat_id)
        if row is not None and proposals.changes_agent(proposal):
            _say(session, row, "open")
            row.proposal_id, row.applied_at, row.came_back = proposal.id, utcnow(), False
            row.since_fix = {"calls": 0, "again": 0}
            out.append(row)
    session.flush()
    return out


def set_status(session: Session, finding_id: str, status: str) -> Finding:
    """A person's word: resolved, dismissed, or neither (open)."""
    row = get(session, finding_id)
    _say(session, row, status)
    session.flush()
    return row


def _say(session: Session, row: Finding, status: str) -> None:
    state, done = _state(session, row), status == "resolved"
    row.status = status
    state.closed_at = utcnow() if done else None
    state.closed_calls = [c["call_id"] for c in row.calls] if done else []
    session.add(row)


def _closed(session: Session, row: Finding) -> Optional[tuple[datetime, set[str]]]:
    """When a person marked it done, and the calls that had shown it by then."""
    if row.status != "resolved":
        return None
    state = _state(session, row)
    if state.closed_at is None:  # no record of when it was closed: go by the row
        return row.last_seen, {c["call_id"] for c in row.calls}
    return state.closed_at, set(state.closed_calls)


def _state(session: Session, row: Finding) -> FindingState:
    state = session.get(FindingState, row.id)
    if state is None:
        session.add(row)
        session.flush()  # the row it belongs to has to be there first
        state = FindingState(finding_id=row.id)
        session.add(state)
    return state


# ---- reading ---------------------------------------------------------------------------------


@dataclass
class Place:
    """Where a finding stands."""

    group: str
    change: Optional[Proposal] = None  # the one up for review, or the one that was applied
    in_draft: bool = False  # that one, applied and still there
    closed_by: Optional[str] = None  # person | calls | not_found


def place_of(session: Session, row: Finding) -> Place:
    facts = _facts(session, row)
    return replace(facts, group=row.status, closed_by="person") if row.status in CLOSED else facts


def _facts(session: Session, row: Finding) -> Place:
    state = session.get(FindingState, row.id)
    fix = session.get(Proposal, row.proposal_id) if row.proposal_id else None
    in_draft = fix is not None and proposals.in_agent(session, fix, store.config_at(session, row.agent_id, "draft"))
    if state is not None and not state.found:
        return Place("resolved", fix, in_draft, "not_found")
    since = row.since_fix or {"calls": 0, "again": 0}
    if in_draft and not since["again"]:
        if since["calls"] >= ENOUGH_NEW_CALLS:
            return Place("resolved", fix, True, "calls")
        return Place("watching", fix, True)
    if row.chat_id is None:
        return Place("suggested", fix, in_draft)
    open_ = session.exec(
        select(Proposal)
        .where(Proposal.chat_id == row.chat_id, Proposal.state.in_(("checking", "ready")))
        .order_by(Proposal.created_at.desc())
    ).all()
    main = next((p for p in open_ if proposals.changes_agent(p)), open_[0] if open_ else None)
    running = session.exec(
        select(func.count()).select_from(ChatRun).where(ChatRun.chat_id == row.chat_id, ChatRun.status == "running")
    ).one()
    if running or (main is not None and main.state == "checking"):
        return Place("investigating", main)
    return Place("ready_to_review", main) if main else Place("suggested", fix, in_draft)


def as_dict(
    session: Session, row: Finding, on: Optional[Counter[int]] = None, draft: Optional[AgentConfig] = None
) -> dict:
    draft = draft or AgentConfig.from_dict(store.config_at(session, row.agent_id, "draft"))
    place = place_of(session, row)
    on = versions_of(session, row.agent_id, [row])[row.id] if on is None else on
    state = session.get(FindingState, row.id)
    of = (state and state.of) or ({str(v): row.of for v in on} if len(on) == 1 else {})
    up = place.change if place.group != "suggested" else None
    return {
        "id": row.id,
        "agent_id": row.agent_id,
        "group": place.group,
        "closed_by": place.closed_by,
        "title": row.title,
        "detail": row.detail,
        "count": row.count,
        "of": row.of,
        "versions": [{"number": v, "calls": on[v], "of": of.get(str(v))} for v in sorted(on, reverse=True)],
        "calls": row.calls,
        "step_ids": row.step_ids,
        "transition_ids": row.transition_ids,
        "guideline_id": row.guideline_id,
        "rule_id": row.rule_id,
        "guideline": next((g.text for g in draft.guidelines if g.id == row.guideline_id), None),
        "check": next((r.text for r in draft.rules if r.id == row.rule_id), None),
        "chat_id": row.chat_id,
        "proposal_id": up.id if up else None,
        "fix": _fix(session, place),
        "came_back": row.came_back and place.group not in ("watching", *CLOSED),
        "since_fix": row.since_fix,
        "first_seen": iso(row.first_seen),
        "last_seen": iso(row.last_seen),
    }


def _fix(session: Session, place: Place) -> Optional[dict[str, Any]]:
    """The change made for it, and how its test calls went."""
    row = place.change
    if row is None:
        return None
    if row.record is not None:
        tests = {k: row.record[k] for k in ("calls", "passed", "runs")}
        older = row.record["calls_on_older_draft"]
    else:
        shown = proposals.as_dict(session, row)["gate"]
        sides = [x["after"] for x in shown["seeds"] if x["after"]]
        tests = {"calls": shown["calls"], **{k: sum(x[k] for x in sides) for k in ("passed", "runs")}}
        older = shown["calls_on_older_draft"]
    about = {"id": row.id, "title": row.title, "state": row.state, "in_draft": place.in_draft}
    return {**about, **tests, "on_older_draft": older}


def list_for(session: Session, agent_id: str) -> list[Finding]:
    """Those with the most calls on the version the draft is based on first, then by all their calls."""
    store.get_agent(session, agent_id)
    rows = _rows(session, agent_id)
    current, on = store.current_version(session, agent_id), versions_of(session, agent_id, rows)
    return sorted(rows, key=lambda f: (-on[f.id][current], -f.count, f.key))


def versions_of(session: Session, agent_id: str, rows: list[Finding]) -> dict[str, Counter[int]]:
    """The versions each finding's calls ran on, with how many on each."""
    ran_on = dict(session.exec(select(Call.id, Call.version_number).where(Call.agent_id == agent_id)).all())
    return {f.id: Counter(ran_on[c["call_id"]] for c in f.calls if c["call_id"] in ran_on) for f in rows}


def newest_version(session: Session, agent_id: str) -> Optional[int]:
    """The newest version that has production calls. One that was only saved says nothing about a finding yet."""
    return session.exec(
        select(func.max(Call.version_number)).where(
            Call.agent_id == agent_id, Call.source == "mock_production", Call.outcome.is_not(None)
        )
    ).one()


def page(session: Session, agent_id: str) -> dict:
    """What the Findings page shows."""
    rows, newest = list_for(session, agent_id), newest_version(session, agent_id)
    on = versions_of(session, agent_id, rows)
    draft = AgentConfig.from_dict(store.config_at(session, agent_id, "draft"))
    shown = {f.id: as_dict(session, f, on[f.id], draft) for f in rows}
    rows.sort(key=lambda f: (not shown[f.id]["came_back"], -on[f.id][newest]))  # what came back is first
    last = session.exec(
        select(FindingsRun).where(FindingsRun.agent_id == agent_id).order_by(FindingsRun.at.desc()).limit(1)
    ).first()
    return {
        "last_run": last and {"at": iso(last.at), "calls": last.calls, "versions": last.versions, "found": last.found},
        "newest_version": newest,
        "findings": [shown[f.id] for f in rows],
    }


def in_words(session: Session, row: Finding) -> str:
    """For the copilot: what was found, on which versions and in which calls."""
    calls = ", ".join(f"{c['call_id']} (line {c['seq']})" for c in row.calls[:40])
    on = sorted(versions_of(session, row.agent_id, [row])[row.id])
    draft = AgentConfig.from_dict(store.config_at(session, row.agent_id, "draft"))
    line = next((g for g in draft.guidelines if g.id == row.guideline_id), None)
    text = f"Finding [{row.id}]: {row.title}\n"
    text += f"It breaks the guideline [{line.id}] {line.text}\n" if line else ""
    text += f"{row.detail}\n"
    if on:
        text += f"Its calls ran on {name_versions(on)}. {_draft_is_on(session, row.agent_id, on)}\n"
    return f"{text}Calls: {calls}{' and more' if len(row.calls) > 40 else ''}"


def _draft_is_on(session: Session, agent_id: str, on: list[int]) -> str:
    current = store.current_version(session, agent_id)
    text = f"The draft is based on version {current}"
    if current in on:
        return f"{text}."
    text += f": these calls are {'older' if max(on) < current else 'not from it'}."
    calls = session.exec(
        select(func.count())
        .select_from(Call)
        .where(Call.agent_id == agent_id, Call.source == "mock_production", Call.version_number == current)
    ).one()
    return text if calls else f"{text} There are no stored calls on version {current} yet."
