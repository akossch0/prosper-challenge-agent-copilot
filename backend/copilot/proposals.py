#
# Proposals: a change to the draft, with its evidence, its checks and what became of it.
#
#   building --finish--> ready --apply--> applied
#                        |   ^
#                        test calls (state "checking")      discarded: a person dropped it
#                                                           replaced: the copilot made a new one
#
# A proposal is ops. What they make of the draft is worked out on the draft as it is now (`fit`), and
# so are lint and the graph check, so an edit elsewhere never puts a proposal out of date. Only what
# both sides changed stops it: a clash is redone, not applied.
#
# Whether to test before applying is the engineer's choice. Apply asks them to name what failed or
# was skipped, and the record keeps it.
#
# The copilot makes, grows and finishes proposals. Editing a finished one by hand, applying, discarding and
# running test calls are for a person: only the API and the command line do them, and copilot/tools.py has no way to.
#
# Applying makes a version, and `undo` goes back to the draft from before it (versions.py).
#
# Every function takes a session and leaves the commit to the caller, as in app/store.
#

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from agent_builder.diff import diff
from agent_builder.edit_rows import edit_rows
from agent_builder.rules import check_graph, missing_refs
from agent_builder.schema import AgentConfig, Rule
from app import rule_checks, store
from app.db import iso, utcnow
from app.models import AgentVersion, Finding, Proposal, ProposalVersion, Seed

from . import check_rows, checks, findings, gate, versions
from .edits import WHOLE, gone, meet, touched
from .ops import OpError, compile_ops
from .versions import Put

OPEN = ("building", "checking", "ready")

NOT_RUN: dict[str, Any] = {
    "calls": "not_run",
    "reasons": [],
    "seeds": [],
    "reproduced": None,
    "progress": {"done": 0, "total": 0},
    "cost_usd": 0.0,
    "config_hash": None,
}


class ProposalError(Exception):
    """A proposal cannot be applied, grown or checked as it is. `code` is the API's 409 code."""

    def __init__(
        self,
        code: Literal["not_ready", "not_accepted", "clash", "cannot_run", "nothing_to_run", "needs_proposal"],
        message: str,
        **details: Any,
    ):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def get(session: Session, proposal_id: str) -> Proposal:
    row = session.get(Proposal, proposal_id)
    if row is None:
        raise store.NotFound(f"proposal {proposal_id} not found")
    return row


def list_for(session: Session, agent_id: str, *, chat_id: Optional[str] = None) -> list[Proposal]:
    store.get_agent(session, agent_id)
    query = select(Proposal).where(Proposal.agent_id == agent_id)
    if chat_id is not None:
        query = query.where(Proposal.chat_id == chat_id)
    return list(session.exec(query.order_by(Proposal.created_at.desc())).all())


@dataclass(frozen=True)
class Frozen:
    """The draft as it was at one moment. A copilot turn works on one, while the user may go on editing."""

    config: dict
    revision: int

    @classmethod
    def now(cls, session: Session, agent_id: str) -> Frozen:
        draft = store.get_draft(session, agent_id)
        return cls(store.canonical(draft.config), draft.revision)


def create(
    session: Session,
    agent_id: str,
    *,
    kind: str,
    ops: list[Any],
    title: str,
    effect: str = "",
    trade_off: str = "",
    why: str = "",
    seed_ids: Optional[list[str]] = None,
    rule_ids: Optional[list[str]] = None,
    evidence: Optional[list[dict]] = None,
    chat_id: Optional[str] = None,
    depends_on: Optional[str] = None,
    frozen: Optional[Frozen] = None,
) -> Proposal:
    """A new proposal in state `building`, on `frozen` or else the draft as it is now. Raises OpError for an op
    that does not apply."""
    frozen = frozen or Frozen.now(session, agent_id)
    row = Proposal(
        agent_id=agent_id,
        chat_id=chat_id,
        kind=kind,
        title=title,
        effect=effect,
        trade_off=trade_off,
        why=why,
        base_revision=frozen.revision,
        draft_config=frozen.config,
        depends_on=depends_on,
        seed_ids=seed_ids or [],
        rule_ids=rule_ids or [],
        evidence=evidence or [],
    )
    if kind == "restore":
        return _add_restore(session, row, ops[0]["version"])
    if kind == "build" and frozen.config["nodes"]:
        raise OpError("the agent already has steps. Propose changes to them, and rules apart from the graph.")
    if depends_on is not None:
        other = get(session, depends_on)
        if other.agent_id != agent_id or other.kind == "graph" or kind != "graph":
            raise OpError("only a graph change can depend on another proposal, and only on a rule or guideline change.")
        if other.state not in (*OPEN, "applied"):
            raise OpError(f"the proposal it depends on is {other.state}.")
    row.base_config = with_dependency(session, row, frozen)
    _compile(row, ops)
    for seed_id in row.seed_ids:
        if store.get_seed(session, seed_id).agent_id != agent_id:
            raise store.NotFound(f"seed {seed_id} not found")
    session.add(row)
    session.flush()
    return row


def _add_restore(session: Session, row: Proposal, number: int) -> Proposal:
    """Going back to a version. It is that version, whatever the draft has become by then."""
    row.ops, row.op_lines = [{"op": "restore_version", "version": number}], [f"Go back to version {number}"]
    row.base_config, row.config = row.draft_config, _version_of(session, row)
    if diff(row.base_config, row.config)["empty"]:
        raise OpError(f"the draft already is version {number}.")
    session.add(row)
    session.flush()
    return row


def _version_of(session: Session, row: Proposal) -> dict:
    """What a restore puts into the draft."""
    return store.config_at(session, row.agent_id, row.ops[0]["version"])


def changes_agent(row: Proposal) -> bool:
    """Whether a caller could notice it: more than guidelines and their checks."""
    return store.config_hash(row.base_config) != store.config_hash(row.config)


def with_dependency(session: Session, row: Proposal, on: Frozen) -> dict:
    """What the ops apply to: that draft, with the rule change this one was made for in it."""
    other = get(session, row.depends_on) if row.depends_on else None
    if other is None or other.state in ("discarded", "replaced"):  # decided against: the fix stands alone
        return on.config
    return with_ops_of(other, on)


def with_ops_of(other: Proposal, on: Frozen) -> dict:
    """The draft with a proposal's ops in it, unless it was applied before that draft."""
    if other.applied_revision is not None and other.applied_revision <= on.revision:
        return on.config
    return compile_ops(AgentConfig.from_dict(on.config), other.kind, other.ops).config.to_dict()


def _compile(row: Proposal, ops: list[Any]) -> None:
    edit = compile_ops(AgentConfig.from_dict(row.base_config), row.kind, ops)
    row.ops, row.op_lines, row.config = edit.ops, edit.lines, edit.config.to_dict()
    row.updated_at = utcnow()
    for column in ("ops", "op_lines", "config"):
        flag_modified(row, column)


def extend(session: Session, proposal_id: str, ops: list[Any]) -> Proposal:
    """Add ops to a proposal that is still being built."""
    row = get(session, proposal_id)
    if row.state != "building":
        raise ProposalError("not_ready", f"This proposal is {row.state}, so it can't grow any more.")
    _compile(row, [*row.ops, *ops])
    session.add(row)
    session.flush()
    return row


def finish(session: Session, proposal_id: str) -> Proposal:
    """It is complete, and can be decided on."""
    row = get(session, proposal_id)
    if row.state != "building":
        raise ProposalError("not_ready", f"This proposal is already {row.state}.")
    if diff(row.base_config, row.config)["empty"]:
        raise OpError("the ops change nothing.")
    return _set(session, row, state="ready", gate=None)


BY_HAND = " (the engineer edited this by hand)"  # at the end of an op's line
HAND_OPS = {
    *("set_instructions", "set_tools", "set_guard", "retarget_transition"),
    *("set_name", "set_persona", "set_voice", "set_model", "set_start"),
}  # those that set one thing, so the last one counts


def edit(session: Session, proposal_id: str, ops: list[Any]) -> Proposal:
    """A person's own edits to a finished proposal: they become ops of it, and their lines say so. Everything
    checked for free follows; test calls made before count as older."""
    row = get(session, proposal_id)
    if row.state != "ready":
        raise ProposalError("not_ready", f"This change is {_STATE_WORDS[row.state]}.")
    if row.kind not in ("change", "graph", "build"):
        raise ProposalError("not_ready", "This change has no steps to edit.")
    now = Frozen.now(session, row.agent_id)
    found = fit(session, row, now)
    if found.clashes:
        raise _clash(found)
    by_hand = [op for op, line in zip(row.ops, row.op_lines) if line.endswith(BY_HAND)]
    before = _ops_beside(row, found.base)
    try:
        _edit(row, row.ops, ops, by_hand)
        fits = not fit(session, row, now).clashes
    except OpError:
        fits = False
    if not fits:  # it is about something the draft got since: go on from the draft as it is now
        row.draft_config, row.base_config, row.base_revision = now.config, found.base, now.revision
        for column in ("draft_config", "base_config"):
            flag_modified(row, column)
        _edit(row, before, ops, by_hand)
    if diff(row.base_config, row.config)["empty"]:
        raise OpError("then nothing is left of this change. Discard it instead.")
    session.add(row)
    session.flush()
    return row


def _edit(row: Proposal, before: list[dict], ops: list[Any], by_hand: list[dict]) -> None:
    _compile(row, before)
    mine = compile_ops(AgentConfig.from_dict(row.config), row.kind, ops).ops
    _compile(row, [*_without(before, mine), *mine])
    row.op_lines = [line + BY_HAND * (op in mine or op in by_hand) for op, line in zip(row.ops, row.op_lines)]


def _without(before: list[dict], mine: list[dict]) -> list[dict]:
    """The ops, less those at the end that `mine` sets again. Further up something may build on one: it stays."""

    def sets(op: dict) -> tuple:
        return op["op"], op.get("step") or op.get("transition")

    end = len(before)
    # One that says which guidelines it comes from stays, or those would look forgotten.
    while end and before[end - 1]["op"] in HAND_OPS and not before[end - 1].get("from_lines"):
        end -= 1
    again = {sets(op) for op in mine}
    return [*before[:end], *(op for op in before[end:] if sets(op) not in again)]


# ---- a check and the change it needs ---------------------------------------------------------
#
# A check can name a step or transition that only a graph change adds. The copilot may propose the two in either
# order and need not say that they belong together: the names do.


def tie(session: Session, row: Proposal) -> list[Proposal]:
    """Tie a new proposal to its other half in the same chat, so that one Apply puts both in. Returns the other
    halves, whose cards look different now."""
    if row.chat_id is None or row.kind not in ("graph", "rules"):
        return []
    others = [p for p in list_for(session, row.agent_id, chat_id=row.chat_id) if p.id != row.id and p.state == "ready"]
    pairs = [(p, row) if row.kind == "rules" else (row, p) for p in others]
    tied = []
    for change, check in pairs:
        if (change.kind, check.kind) != ("graph", "rules") or not _free_to_tie(session, change):
            continue
        if not _missing(check, change.draft_config) or _missing(check, change.config):
            continue
        try:
            base = with_ops_of(check, Frozen(change.draft_config, change.base_revision))
        except OpError:  # made on a newer draft than the change: they stay two cards
            continue
        change.depends_on, change.base_config = check.id, base
        change.rule_ids = list(dict.fromkeys([*change.rule_ids, *(r.id for r in _checks_of(check))]))
        _compile(change, change.ops)
        flag_modified(change, "base_config")
        session.add(change)
        session.flush()
        tied.append(check if change is row else change)
    return tied


def _free_to_tie(session: Session, change: Proposal) -> bool:
    other = get(session, change.depends_on) if change.depends_on else None
    return other is None or other.state in ("discarded", "replaced")


def _checks_of(row: Proposal) -> list[Rule]:
    return [Rule.model_validate(op["rule"]) for op in row.ops if isinstance(op.get("rule"), dict)]


def _missing(check: Proposal, config: dict) -> bool:
    """Whether a check names something this agent doesn't have."""
    agent = AgentConfig.from_dict(config)
    return any(missing_refs(rule, agent) for rule in _checks_of(check))


def _made_for(session: Session, row: Proposal, draft: dict) -> Optional[Proposal]:
    """The graph change that adds what this check names and the draft lacks: an open one, else the latest."""
    if row.kind != "rules" or row.state not in OPEN or not _missing(row, draft):
        return None
    changes = [p for p in list_for(session, row.agent_id) if changes_agent(p)]
    fitting = [p for p in changes if not _missing(row, p.config)]
    return next((p for p in fitting if p.state in OPEN), fitting[0] if fitting else None)


def _set(session: Session, row: Proposal, **changes: Any) -> Proposal:
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    session.add(row)
    session.flush()
    return row


# ---- its test calls (gate.py) ----------------------------------------------------------------


def can_call(session: Session, row: Proposal) -> Fit:
    """The change on the draft as it is now. Raises when nobody can call it."""
    if row.state != "ready":
        raise ProposalError("not_ready", f"This change is {_STATE_WORDS[row.state]}.")
    found = fit(session, row)
    if found.clashes:
        raise _clash(found)
    return found


def begin_calls(session: Session, proposal_id: str) -> Proposal:
    row = get(session, proposal_id)
    found = can_call(session, row)
    if store.config_hash(found.base) == store.config_hash(found.config):
        raise ProposalError("nothing_to_run", "A change to the guidelines changes nothing a caller could notice.")
    if any(p["severity"] == "error" for p in store.problem_dicts(found.config)):
        raise ProposalError("cannot_run", "With this change the agent has errors, so it can't take calls.")
    if gate.estimate(session, row, found.base, found.config) is None:
        raise ProposalError("nothing_to_run", "There is no caller this change could reach.")
    return _set(session, row, state="checking")


def set_calls(session: Session, proposal_id: str, calls: dict) -> None:
    row = get(session, proposal_id)
    row.gate = json.loads(json.dumps(calls))
    flag_modified(row, "gate")
    _set(session, row)


def end_calls(session: Session, proposal_id: str, status: str, **extra: Any) -> None:
    """They are over. What was decided about the proposal meanwhile stands."""
    row = get(session, proposal_id)
    gate_ = {**NOT_RUN, **(row.gate or {}), "calls": status, **extra}
    gate_["progress"] = {k: gate_["progress"][k] for k in ("done", "total")}  # and no seconds left
    for side in (seed[k] for seed in gate_["seeds"] for k in ("before", "after") if seed[k]):
        side |= {"running": 0, "live": []}
    set_calls(session, proposal_id, gate_)
    if row.state == "checking":
        _set(session, row, state="ready")


# ---- against the draft as it is now ----------------------------------------------------------


@dataclass
class Fit:
    """What a proposal makes of the draft as it is now, or where the two clash."""

    base: dict  # the draft, with the check this one was made for in it
    config: Optional[dict] = None  # that with the change in it; None when they clash
    clashes: list[dict] = field(default_factory=list)


def fit(session: Session, row: Proposal, now: Optional[Frozen] = None) -> Fit:
    if row.state not in OPEN:
        return Fit(row.base_config, row.config)
    now = now or Frozen.now(session, row.agent_id)
    if row.kind == "restore":
        return Fit(now.config, _version_of(session, row))
    try:
        base = with_dependency(session, row, now)
    except OpError:
        return Fit(row.base_config, clashes=[gone(None)])
    if base == row.base_config:
        return Fit(row.base_config, row.config)
    mine = touched(row.draft_config, now.config)
    if row.depends_on is not None:  # what its check did to the draft is not the user's edit
        for key in touched(row.draft_config, row.base_config):
            mine.pop(key, None)
    ops = _ops_beside(row, base)
    if len(ops) < len(row.ops):
        mine.pop(NAME, None)
    clashes = meet(mine, touched(row.base_config, row.config))
    if clashes:
        return Fit(base, clashes=clashes)
    try:
        return Fit(base, compile_ops(AgentConfig.from_dict(base), row.kind, ops).config.to_dict())
    except OpError as e:
        line = row.op_lines[row.ops.index(ops[e.index])] if e.index is not None else None
        return Fit(base, clashes=[gone(line, e.message)])


NAME = ("agent", "agent", "name")


def _ops_beside(row: Proposal, base: dict) -> list[dict]:
    """Its ops for the draft as it is now. An agent the user renamed since keeps the user's name: that is no reason
    to refuse everything else. A change of nothing but the name is still a clash."""
    others = [op for op in row.ops if op["op"] != "set_name"]
    return others if others and base["name"] != row.draft_config["name"] else row.ops


# ---- what a person does with it ------------------------------------------------------------


def apply(
    session: Session, proposal_id: str, *, keep: bool = True, accept: Sequence[str] = ()
) -> tuple[Proposal, Put, list[Proposal]]:
    """Put the change into the draft as it is now, in one revision, and make a version of it. Edits that are in no
    version yet get one of their own first.

    `accept` names what the engineer saw had failed or was skipped; anything missing in it refuses. With `keep` the
    check the change was made for goes in with it, and the callers the copilot wrote for it are saved. Returns
    (proposal, what was written, everything applied). Raises ProposalError, and nothing is written then."""
    row = get(session, proposal_id)
    if row.state == "checking":
        raise ProposalError("not_accepted", "The test calls are still running.", missing=["calls_stopped"])
    if row.state != "ready":
        raise ProposalError("not_ready", f"This change is {_STATE_WORDS[row.state]}.")
    draft = store.get_draft(session, row.agent_id)
    now = Frozen(store.canonical(draft.config), draft.revision)
    found = fit(session, row, now)
    if found.clashes:
        raise _clash(found)
    shown = as_dict(session, row, now=now)
    if shown["needs_proposal"]:
        first = get(session, shown["needs_proposal"])
        message = f"This check needs '{first.title}'. Apply that change, and the check goes in with it or after it."
        raise ProposalError("needs_proposal", message, proposal_id=first.id)
    missing = [what for what in to_accept(shown) if what not in accept]
    if missing:
        raise ProposalError("not_accepted", " ".join(ACCEPT_WORDS[m] for m in missing), missing=missing)
    check = _open_check(session, row)
    base, config = found.base, found.config
    if check is not None and not keep:
        base = now.config
        config = compile_ops(AgentConfig.from_dict(base), row.kind, _ops_beside(row, base)).config.to_dict()
    kept = {k: shown["keeps"][k] for k in ("checks", "callers")} if keep and shown["keeps"] else None
    store.hold_draft(session, draft)
    before = versions.save_edits(session, row.agent_id)
    draft = store.save_draft(session, row.agent_id, config, base_revision=now.revision)
    if keep:
        for seed in _new_callers(session, row):
            seed.kept = True
    applied = [check, row] if check is not None and keep else [row]
    for one in applied:
        _set(session, one, state="applied", applied_revision=draft.revision)
    row.record = _record(session, row, shown, accept, kept)
    row.draft_config, row.base_config, row.config = now.config, base, config
    for column in ("record", "draft_config", "base_config", "config"):
        flag_modified(row, column)
    _set(session, row)
    put = versions.make(session, before, row.title, author="copilot")
    if put.version is not None:
        for one in applied:
            session.merge(ProposalVersion(proposal_id=one.id, version_id=put.version.id, back_to=before.number))
        session.flush()
    return row, put, applied


def made_by(session: Session, row: Proposal) -> tuple[Optional[AgentVersion], Optional[int]]:
    """The version that applying it made, and the one it was made on."""
    link = session.get(ProposalVersion, row.id)
    return (session.get(AgentVersion, link.version_id), link.back_to) if link else (None, None)


def undo_of(session: Session, row: Proposal) -> Optional[dict]:
    """The version an undo goes back to. None once there is a newer version: then it takes a restore."""
    version, back_to = made_by(session, row)
    if version is None or store.latest_version(session, row.agent_id).number != version.number:
        return None
    return {"to": back_to}


def undo(session: Session, proposal_id: str) -> tuple[Proposal, Put]:
    """Put back the draft from before it was applied."""
    row = get(session, proposal_id)
    if undo_of(session, row) is None:
        message = "It can't be undone: it isn't what made the latest version. Restore a version instead."
        raise ProposalError("not_ready", message)
    return row, versions.go_back(session, row.agent_id, row.draft_config, undo_of(session, row)["to"])


ACCEPT_WORDS = {
    "graph_failed": "The graph check failed.",
    "calls_not_run": "No test calls were made.",
    "calls_failed": "Test calls failed.",
    "calls_stopped": "The test calls were stopped before they were done.",
    "calls_on_older_draft": "The test calls ran before the draft was edited.",
}


def to_accept(shown: dict) -> list[str]:
    """What somebody who applies this has to have seen, from the proposal as it is shown."""
    gate_, out = shown["gate"], []
    if gate_["graph"] == "failed":
        out.append("graph_failed")
    calls = gate_["calls"]
    if calls == "not_run" and shown["estimate"]:
        out.append("calls_not_run")
    if calls in ("failed", "error"):
        out.append("calls_failed")
    if calls == "stopped":
        out.append("calls_stopped")
    if gate_["calls_on_older_draft"]:
        out.append("calls_on_older_draft")
    return out


def _open_check(session: Session, row: Proposal) -> Optional[Proposal]:
    """The proposal with the check this one was made for, while nobody has decided on it."""
    other = get(session, row.depends_on) if row.depends_on else None
    return other if other is not None and other.state in OPEN else None


def _record(session: Session, row: Proposal, shown: dict, accept: Sequence[str], kept: Optional[dict]) -> dict:
    """What was known when it was applied. The version it ends up in carries it too."""
    finding = findings.of_chat(session, row.chat_id)
    sides = [x["after"] for x in shown["gate"]["seeds"] if x["after"]]
    lines = {g["id"]: g["text"] for g in shown["guidelines"]}
    line = next(iter(lines), None)
    return {
        "proposal_id": row.id,
        "title": row.title,
        "why": row.evidence[0]["note"] if row.evidence and not row.why else row.why or row.effect,
        "chat_id": row.chat_id,
        "finding_id": finding.id if finding else None,
        "call_ids": list(dict.fromkeys(e["call_id"] for e in row.evidence)),
        "guideline": {"id": line, "text": lines[line]} if line else None,
        **{k: shown["gate"][k] for k in ("graph", "calls", "calls_on_older_draft", "reasons")},
        "passed": sum(x["passed"] for x in sides),
        "runs": sum(x["runs"] for x in sides),
        "accepted": [a for a in to_accept(shown) if a in accept],
        "kept": kept,
        "applied_at": iso(utcnow()),
    }


def changes_since(session: Session, agent_id: str) -> list[dict]:
    """The records of what was applied since the latest version and is still in the draft."""
    latest = store.latest_version(session, agent_id)
    since = latest.draft_revision if latest else 0
    draft = store.canonical(store.get_draft(session, agent_id).config)
    rows = session.exec(
        select(Proposal)
        .where(Proposal.agent_id == agent_id, Proposal.applied_revision > since, Proposal.record.is_not(None))
        .order_by(Proposal.applied_revision)
    ).all()
    out, later = [], set()
    for row in reversed(rows):
        done = touched(row.base_config, row.config).keys()
        # One taken out and made again counts once: what is in the draft is the later one's.
        if row.record and not done <= later and _still_in(row, draft):
            out.append(row.record)
            later |= done
    return out[::-1]


def _still_in(row: Proposal, draft: dict) -> bool:
    """Whether anything the change did is still as it left it. Undone, or restored away, it is not."""
    done = touched(row.base_config, row.config)
    differs = touched(row.config, draft)
    return any(key not in differs and (key[0], key[1], WHOLE) not in differs for key in done)


# What decides where a call can go. The rest is wording: it can be edited without taking a change out.
ROUTE = {WHOLE, "target", "step", "requires", "tools", "end", "initial_node"}


def in_agent(session: Session, row: Proposal, config: dict) -> bool:
    """Whether an agent has an applied change in it. The one answer for its card, for the finding it was made for and
    for which versions' calls count: judged by the finding's check, or else by the checks it was made for."""
    finding = session.exec(select(Finding).where(Finding.proposal_id == row.id)).first()
    return is_in(row, config, [finding.rule_id] if finding and finding.rule_id else row.rule_ids)


def is_in(row: Proposal, config: dict, rule_ids: Sequence[str] = ()) -> bool:
    """The same, also after edits on top.

    Made for checks that hold on the graph because of it: while they all hold. Otherwise while its whole route is as it
    left it. Only a change that is nothing but wording is judged by its wording: at least half of it."""
    held = _made_them_hold(row, rule_ids)
    if held:
        agent = AgentConfig.from_dict(config)
        return all(check_graph(rule, agent).status == "enforced" for rule in held)
    done, differs = touched(row.base_config, row.config), touched(row.config, config)
    rerouted = {(kind, id_) for kind, id_, field in differs if field in ROUTE}

    def kept(kind: str, id_: str, field: str) -> bool:
        if field == WHOLE and (kind, id_) in rerouted:
            return False  # a new transition that now leads elsewhere is not the one that was added
        return not {(kind, id_, field), (kind, id_, WHOLE)} & differs.keys()

    route = [key for key in done if key[2] in ROUTE and key[0] not in ("guideline", "rule")]
    if route:
        return all(kept(*key) for key in route)
    return bool(done) and sum(kept(*key) for key in done) * 2 >= len(done)


def _made_them_hold(row: Proposal, rule_ids: Sequence[str]) -> list[Rule]:
    """Those of the checks that the graph keeps with this change and didn't without."""
    before, after = AgentConfig.from_dict(row.base_config), AgentConfig.from_dict(row.config)

    def holds(rule: Rule, agent: AgentConfig) -> bool:
        return check_graph(rule, agent).status == "enforced"

    return [r for r in after.rules if r.id in rule_ids and holds(r, after) and not holds(r, before)]


def _clash(found: Fit) -> ProposalError:
    message = "It clashes with your edits. " + " ".join(c["text"] for c in found.clashes)
    return ProposalError("clash", message, clashes=found.clashes)


_STATE_WORDS = {
    "applied": "already applied",
    "discarded": "discarded",
    "replaced": "replaced by a newer one",
    "ready": "ready",
    "building": "still being built",
    "checking": "still taking test calls",
}


def discard(session: Session, proposal_id: str) -> Proposal:
    row = get(session, proposal_id)
    if row.state == "applied":
        raise ProposalError("not_ready", "It is already applied. Undo it, or restore a version.")
    return _set(session, row, state="discarded") if row.state in OPEN else row


def replace(session: Session, old_id: str, new_id: str) -> Proposal:
    """The copilot made a new one in place of this one. Final, like discarded."""
    row = get(session, old_id)
    return _set(session, row, state="replaced", replaced_by=new_id) if row.state in OPEN else row


def fail_interrupted(session: Session) -> None:
    """The server restarted: test calls that were running are not running any more."""
    for row in session.exec(select(Proposal).where(Proposal.state == "checking")).all():
        end_calls(session, row.id, "stopped")


# ---- reading -------------------------------------------------------------------------------


def aim_of(row: Proposal) -> str:
    """What callers get when it works. A change keeps it in `effect`, which says something else for the other kinds."""
    return row.effect if row.kind == "change" else ""


def as_dict(session: Session, row: Proposal, *, full: bool = False, now: Optional[Frozen] = None) -> dict:
    now = now or Frozen.now(session, row.agent_id)
    found = fit(session, row, now)
    built = row.state != "building"
    # While it clashes, the checks are those of the change as it was made.
    base, config = (found.base, found.config) if found.config else (row.base_config, row.config)
    version, _ = made_by(session, row)
    if row.state in OPEN and found.config:
        was, becomes = now.config, found.config
    else:
        was, becomes = row.draft_config, row.config
    calls = {**NOT_RUN, **(row.gate or {})}
    first = _made_for(session, row, now.config)
    waits = first is not None and first.state in OPEN
    if waits:  # checked on the agent it is meant for
        graph = first.config
        on = {**graph, "guidelines": base["guidelines"]}, {**graph, "guidelines": config["guidelines"]}
    else:
        on = base, config
    out = {
        "id": row.id,
        "agent_id": row.agent_id,
        "chat_id": row.chat_id,
        "kind": row.kind,
        "title": row.title,
        "effect": "" if row.kind == "change" else row.effect,
        "aim": aim_of(row),
        "trade_off": row.trade_off,
        "why": row.why,
        "state": row.state,
        "clashes": found.clashes,
        "replaced_by": row.replaced_by,
        "changes_your_edits": row.changes_your_edits,
        "base_revision": row.base_revision,
        "depends_on": row.depends_on,
        "ops": row.ops,
        "op_lines": row.op_lines,
        "edits": edit_rows(was, becomes),
        "restores": row.ops[0]["version"] if row.kind == "restore" else None,
        "version": version.number if version else None,
        "undo": undo_of(session, row),
        "broken_callers": _broken_callers(session, row, was, becomes),
        "seed_ids": row.seed_ids,
        "new_callers": [store.seed_dict(x) for x in _written_for(session, row)],
        "rule_ids": row.rule_ids,
        "evidence": row.evidence,
        "needs_proposal": first.id if waits else None,
        "gate": _gate(session, row, *on, calls, lost=None if waits else first) if built else None,
        "estimate": gate.estimate(session, row, base, config) if row.state == "ready" and found.config else None,
        "uncovered": checks.uncovered(config, base, row.ops, _lines_of(session, row)) if built else [],
        "guidelines": _guidelines(session, row, config),
        "keeps": _keeps(session, row),
        "applied_revision": row.applied_revision,
        "in_draft": in_agent(session, row, now.config) if row.state == "applied" else None,
        "record": row.record,
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }
    out["checks"] = check_rows.rows(out, first_draft=not base["nodes"])
    if full:
        out["base"] = found.base
        out["before"] = row.draft_config if row.state == "applied" else None
        out["config"] = found.config
        out["diff"] = diff(base, found.config) if found.config else None
        out["lines"] = rule_checks.lines_of(session, row.agent_id, AgentConfig.from_dict(config), calls=False)
        out["problems"] = store.problem_dicts(found.config) if found.config else []
    return out


def _gate(
    session: Session, row: Proposal, base: dict, config: dict, calls: dict, *, lost: Optional[Proposal] = None
) -> dict:
    """`lost`: the graph change its check was made for, when that is not in the draft and won't be."""
    free = checks.free(base, config, row.rule_ids)
    if lost is not None:
        agent = AgentConfig.from_dict(config)
        for rule in _checks_of(row):
            if missing_refs(rule, agent):
                start = f"'{rule.text}' can't be checked."
                for r in free["reasons"]:
                    if r["text"].startswith(start):
                        r["text"] = f"{start} It was made for '{lost.title}', which isn't in your draft."
    shown = [r["rule_id"] for r in free["rules"] if r["target"]]
    tested = calls.pop("config_hash", None)
    calls.pop("detail", None)
    return {
        **free,
        **calls,
        "reasons": [*free["reasons"], *calls["reasons"]],
        "stored_calls": checks.stored_calls(session, row.agent_id, config, shown),
        "calls_on_older_draft": calls["calls"] != "not_run" and tested != store.config_hash(config),
    }


def _broken_callers(session: Session, row: Proposal, before: dict, after: dict) -> list[dict]:
    """The saved callers who expect to end in a step that this removes."""
    removed = {n["id"] for n in before["nodes"]} - {n["id"] for n in after["nodes"]}
    seeds = store.list_seeds(session, row.agent_id) if removed else []
    return [{"id": s.id, "name": s.name} for s in seeds if removed & set(s.expect.get("end_steps") or [])]


def _lines_of(session: Session, row: Proposal) -> list[str]:
    """The guideline lines of the checks a proposal is for: its own, or those it was made with."""
    ops = [*row.ops, *(get(session, row.depends_on).ops if row.depends_on else [])]
    return [op["rule"]["guideline_id"] for op in ops if isinstance(op.get("rule"), dict)]


def _guidelines(session: Session, row: Proposal, config: dict) -> list[dict]:
    """What the clinic wants that this change serves."""
    targets = {g["id"] for g in config["guidelines"] for c in g["checks"] if c["id"] in row.rule_ids}
    ids = targets | set(_lines_of(session, row))
    return [{"id": g["id"], "text": g["text"]} for g in config["guidelines"] if g["id"] in ids]


def _keeps(session: Session, row: Proposal) -> Optional[dict]:
    """What applying it with `keep` leaves behind for later changes to be tested against."""
    if row.record is not None:
        return row.record["kept"]
    if row.state not in OPEN:
        return None
    check, callers = _open_check(session, row), _new_callers(session, row)
    out = {
        "checks": [op["rule"]["text"] for op in (check.ops if check else []) if isinstance(op.get("rule"), dict)],
        "callers": [seed.name for seed in callers],
        "goals": [seed.goal for seed in callers],
    }
    return out if out["checks"] or out["callers"] else None


def _written_for(session: Session, row: Proposal) -> list[Seed]:
    """The callers the copilot wrote for this change that aren't among the agent's saved ones."""
    also = store.list_seeds(session, row.agent_id, also=row.seed_ids) if row.seed_ids else []
    return [seed for seed in also if not seed.kept]


def _new_callers(session: Session, row: Proposal) -> list[Seed]:
    """The callers written for this change that are worth keeping: not one who never got to what it changes, who
    would go on failing whatever anybody changes."""
    stuck = {x["seed_id"] for x in (row.gate or {}).get("seeds", []) if x["verdict"] == "not_reached"}
    seeds = [store.get_seed(session, i) for i in row.seed_ids if i not in stuck]
    return [seed for seed in seeds if not seed.kept]
