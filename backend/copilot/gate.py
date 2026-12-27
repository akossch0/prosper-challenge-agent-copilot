#
# Test calls: simulated callers on a change, run when a person asks for them, never by themselves.
#
#   plan(session, row, found)     # who calls how often, and what can be reused: the estimate on the card
#   start(proposal_id)            # in the background, state "checking"
#   stop(proposal_id)             # what already ran stays
#   await run(proposal_id)        # the same, awaited (the command line)
#
# Whether a call went well is judging.py's to say. What the card shows of all this is check_rows.py.
#
# About ten calls. The callers the change is for make 2 on the agent before and 3 on
# the change. Everybody else it can reach makes 1. Only when that one fails do they make 2 more, and
# up to 3 on the agent before, to tell chance from damage. Somebody who failed before as well has not
# been spared by that: when every call on the change fails for a reason no call had before, that is damage
# too. Calls already made on the same agent by
# the same caller are reused, and so is a rehearsal the copilot made on exactly this change.
#
# The rest of `gate` on a proposal, lint and the graph check, is free and always current: checks.py.
#

from __future__ import annotations

import asyncio
import json
import math
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from loguru import logger
from sqlmodel import Session, func, select

from agent_builder.graph import reachable, successors
from agent_builder.rules import check_trace
from agent_builder.schema import AgentConfig
from app import costs, store, tasks, trace
from app.db import session_scope
from app.models import Draft, Proposal, SeedRun
from app.settings import readers_enabled
from harness.seeds import MAX_PARALLEL, SeedSpec, run_seed, seed_hash, spec_of

from . import findings, judging, proposals, stream
from .check_rows import one_of
from .edits import touched

TARGET_BEFORE, TARGET_AFTER = 2, 3
OTHER_AFTER, OTHER_MORE, OTHER_BEFORE = 1, 2, 3
FIRST_DRAFT = 2  # an agent that had no steps: every caller, on the change only
MUCH_WORSE = 0.5  # half the calls: 3 of 3 to 1 of 3 is damage, 3 of 3 to 2 of 3 can be chance

SECONDS_PER_CALL = 55  # measured; calls in one round run side by side
USD_PER_CALL = 0.037  # until this agent has calls of its own to go by
SECONDS_TO_READ, USD_TO_READ = 6, 0.004  # what the readers add to a call

_running: dict[str, asyncio.Task] = {}  # proposal id -> its test calls


# ---- who calls how often ---------------------------------------------------------------------


@dataclass
class Caller:
    seed_id: str
    name: str
    spec: SeedSpec
    target: bool
    reached: bool = True
    before_made: list[str] = field(default_factory=list)  # calls to reuse
    after_made: list[str] = field(default_factory=list)
    before: int = 0  # calls wanted, reused ones included
    after: int = 0

    @property
    def new_calls(self) -> int:
        return max(0, self.before - len(self.before_made)) + max(0, self.after - len(self.after_made))


def plan(session: Session, row: Proposal, base: dict, config: dict) -> list[Caller]:
    before, after = AgentConfig.from_dict(base), AgentConfig.from_dict(config)
    has_before = not _errors(base)
    before_hash, after_hash = store.config_hash(before), store.config_hash(after)
    if before_hash == after_hash:
        return []
    changed = changed_steps(before, after)
    # Tested before on exactly this change: whoever presses the button again wants to see new calls.
    again = (row.gate or {}).get("config_hash") == after_hash
    out = []
    for seed in store.list_seeds(session, row.agent_id, also=row.seed_ids):
        spec = spec_of(seed)
        made = _made(session, row.agent_id, spec, before_hash) if has_before else []
        target = seed.id in row.seed_ids
        c = Caller(seed.id, seed.name, spec, target, before_made=made)
        c.after_made = [] if again else _made(session, row.agent_id, spec, after_hash, purpose="rehearsal")
        if not has_before:
            c.after = FIRST_DRAFT
        elif target:
            c.before, c.after = TARGET_BEFORE, TARGET_AFTER
        else:
            c.reached = _reached(session, c, before, changed)
            c.after = OTHER_AFTER if c.reached else 0
        c.before_made, c.after_made = made[-c.before :] if c.before else [], c.after_made[-c.after :] if c.after else []
        out.append(c)
    return sorted(out, key=lambda c: not c.target)


def _made(
    session: Session, agent_id: str, spec: SeedSpec, config_hash: str, purpose: Optional[str] = None
) -> list[str]:
    ids = store.seed_runs(
        session, agent_id=agent_id, config_hash=config_hash, seed_hash=seed_hash(spec), purpose=purpose
    )
    return [i for i in ids if store.get_call(session, i).outcome not in (None, "error")]


def _errors(config: dict) -> bool:
    return any(p["severity"] == "error" for p in store.problem_dicts(config))


def changed_steps(before: AgentConfig, after: AgentConfig) -> Optional[set[str]]:
    """The names of the old agent's steps in which a call would notice the change. None: in all of them."""
    out: set[str] = set()
    owners = {e.id: n.name for n in (*before.nodes, *after.nodes) for e in n.edges}
    names = {n.id: n.name for n in before.nodes}
    for touch in touched(before.to_dict(), after.to_dict()).values():
        if touch.kind in ("agent", "input") or touch.kind == "transition" and touch.id not in owners:
            return None  # the persona, the start, an input, or a transition every step has
        if touch.kind == "step":
            out.add(names.get(touch.id, touch.name))
        elif touch.kind == "transition":
            out.add(owners[touch.id])
    return out


def _reached(session: Session, caller: Caller, before: AgentConfig, changed: Optional[set[str]]) -> bool:
    """Whether this caller can notice the change: by the calls they made on the agent before, if there are any, else
    by the graph, whether a changed step is on a way to where they should end."""
    if changed is None:
        return True
    if caller.before_made:
        return any(changed & set(trace.load_trace(session, i)["path"]) for i in caller.before_made)
    ends = [n.name for n in before.nodes if n.id in caller.spec.expect.end_steps]
    if not ends:
        return True
    own = successors(before, include_global=False)
    ways = {s for s in reachable(own, before.initial_node) if reachable(own, s) & set(ends)}
    return bool(changed & ways)


_estimates: dict[tuple, Optional[dict]] = {}


def estimate(session: Session, row: Proposal, base: dict, config: dict) -> Optional[dict]:
    """What pressing the button would make. None when there is nothing to call."""
    before_hash, after_hash = store.config_hash(base), store.config_hash(config)
    if before_hash == after_hash or _errors(config):  # a caller could notice nothing, or there is nobody to call
        return None
    if store.config_hash({**config, "voice_id": base.get("voice_id")}) == before_hash:  # these calls have no sound
        return None
    seeds = [store.seed_dict(s) for s in store.list_seeds(session, row.agent_id, also=row.seed_ids)]
    n_runs = session.exec(select(func.count()).select_from(SeedRun).where(SeedRun.agent_id == row.agent_id)).one()
    tested = (row.gate or {}).get("config_hash")
    key = (
        row.id,
        before_hash,
        after_hash,
        json.dumps(seeds, sort_keys=True),
        n_runs,
        tested,
        readers_enabled(),
    )
    if key not in _estimates:
        if len(_estimates) > 500:
            _estimates.clear()
        callers = [c for c in plan(session, row, base, config) if c.new_calls]
        calls = sum(c.new_calls for c in callers)
        known = session.exec(
            select(func.avg(SeedRun.cost_usd)).where(SeedRun.agent_id == row.agent_id, SeedRun.cost_usd.is_not(None))
        ).one()
        _estimates[key] = calls and {
            "calls": calls,
            "callers": len(callers),
            "targets": sum(c.target for c in callers),  # those the change is for
            "seconds": math.ceil(calls / MAX_PARALLEL) * _seconds_per_call(),
            "cost_usd": round(calls * ((known or USD_PER_CALL) + (USD_TO_READ if readers_enabled() else 0)), 2),
        }
    return _estimates[key] or None


def _seconds_per_call() -> int:
    return SECONDS_PER_CALL + (SECONDS_TO_READ if readers_enabled() else 0)


# ---- running them ------------------------------------------------------------------------------


def start(proposal_id: str) -> asyncio.Task:
    """Raises ProposalError when there is nothing to run, or it can't be."""
    with session_scope() as s:
        proposals.begin_calls(s, proposal_id)
    task = tasks.spawn(run(proposal_id), name=f"calls-{proposal_id}", kind="gate")
    _running[proposal_id] = task
    task.add_done_callback(lambda t: _running.pop(proposal_id) if _running.get(proposal_id) is t else None)
    announce(proposal_id)
    return task


def stop(proposal_id: str) -> bool:
    """End the calls now. What already ran stays on the card."""
    task = _running.pop(proposal_id, None)
    if task is None:
        return False
    task.cancel()
    with session_scope() as s:
        proposals.end_calls(s, proposal_id, "stopped")
    announce(proposal_id)
    return True


async def run(proposal_id: str) -> dict:
    """The calls of a proposal in state `checking`. Returns it as the API shows it."""
    try:
        status, extra = await _Calls(proposal_id).run(), {}
    except Exception as e:  # our own bug or a broken service: the card must not stay on "running"
        logger.exception(f"[calls {proposal_id}] broke")
        status = "error"
        extra = {
            "reasons": [_reason("The test calls broke off. Run them again.")],
            "detail": f"{type(e).__name__}: {e}",
        }
    with session_scope() as s:
        proposals.end_calls(s, proposal_id, status, **extra)
    return announce(proposal_id)


def _reason(text: str) -> dict:
    return {"from": "calls", "text": text}


class _Calls:
    def __init__(self, proposal_id: str):
        self.id = proposal_id
        with session_scope() as s:
            row = proposals.get(s, proposal_id)
            found = proposals.fit(s, row)
            self.agent_id = row.agent_id
            self.before, self.after = AgentConfig.from_dict(found.base), AgentConfig.from_dict(found.config)
            self.callers = plan(s, row, found.base, found.config)
            self.rules = [r for r in self.after.rules if r.id in row.rule_ids]  # the checks the change is for
        self.changed = _where(self.before, self.after) if self.before_runs else None
        self.reached: set[str] = set()  # the callers with a call that says something about the change
        self.costs: list[Optional[float]] = []
        self.began: list[float] = []  # when each call that runs now began
        self.rows = {
            c.seed_id: {
                "seed_id": c.seed_id,
                "name": c.name,
                "target": c.target,
                "before": _no_runs(c.before) if c.before else None,
                "after": _no_runs(c.after) if c.reached else None,
                "verdict": None if c.reached else "unaffected",
            }
            for c in self.callers
        }
        self.out: dict[str, Any] = {
            "calls": "running",
            "reasons": [],
            "seeds": list(self.rows.values()),
            "reproduced": None,
            "progress": {"done": 0, "total": sum(c.new_calls for c in self.callers)},
            "cost_usd": 0.0,
            "config_hash": store.config_hash(self.after),
        }

    def _save(self) -> None:
        progress = self.out["progress"]
        waiting = progress["total"] - progress["done"] - len(self.began)
        each, now = _seconds_per_call(), time.monotonic()
        going = max((max(5, each - (now - t)) for t in self.began), default=0)
        progress["seconds_left"] = round(going + math.ceil(max(0, waiting) / MAX_PARALLEL) * each)
        with session_scope() as s:
            proposals.set_calls(s, self.id, self.out)
        announce(self.id)

    async def run(self) -> Literal["passed", "failed"]:
        jobs = []
        for c in self.callers:
            jobs += self._jobs(c, "before", c.before_made, c.before)
            jobs += self._jobs(c, "after", c.after_made, c.after)
        self._save()
        await self._work(jobs)
        more = []
        for c in self.callers:
            row = self.rows[c.seed_id]
            if not c.target and c.reached and self.before_runs and row["after"]["passed"] < row["after"]["runs"]:
                # One failure can be chance. Two more calls, and what it was like before, tell.
                row["before"] = _no_runs(OTHER_BEFORE)
                row["after"]["planned"] += OTHER_MORE
                with session_scope() as s:
                    made = _made(s, self.agent_id, c.spec, store.config_hash(self.before))[-OTHER_BEFORE:]
                more += self._jobs(c, "before", made, OTHER_BEFORE) + self._jobs(c, "after", [], OTHER_MORE)
        self.out["progress"]["total"] += len(more)
        await self._work(more)
        await asyncio.gather(*(self._compare(row) for row in self.rows.values()))
        for row in self.rows.values():
            row["verdict"] = row["verdict"] or _verdict(row, reached=row["seed_id"] in self.reached)
        self.out["reasons"] = [r for row in self.rows.values() if (r := _why(row))]
        missed = [r["name"] for r in self.rows.values() if r["target"] and r["verdict"] == "not_reached"]
        targets = [r for r in self.rows.values() if r["target"] and r["before"] and r["verdict"] != "not_reached"]
        if missed and not targets:
            who = " and ".join(f"'{name}'" for name in missed)
            self.out["reasons"].append(_reason(f"{who} never got to what changed, so no call shows that it helps."))
        if targets:
            self.out["reproduced"] = any(r["before"]["passed"] < r["before"]["runs"] for r in targets)
        self._save()
        return "failed" if self.out["reasons"] else "passed"

    @property
    def before_runs(self) -> bool:
        return not _errors(self.before.to_dict())

    def _jobs(self, caller: Caller, side: str, made: Iterable[str], wanted: int) -> list[tuple]:
        """The calls to count: those that exist, and those to make."""
        made = list(made)
        return [(caller, side, i) for i in made] + [(caller, side, None)] * max(0, wanted - len(made))

    async def _work(self, jobs: list[tuple]) -> None:
        await asyncio.gather(*(self._one(*job) for job in jobs))

    async def _one(self, caller: Caller, side: str, made: Optional[str]) -> None:
        row = self.rows[caller.seed_id][side]
        if made:
            await self._count(row, caller, side, made, rehearsal=side == "after")
            return
        began: list[float] = []

        def begun() -> None:
            row["running"] += 1
            began.append(time.monotonic())
            self.began += began
            self._save()

        mine: list[str] = []  # the id, also of a call that breaks

        def stored(call_id: str) -> None:
            mine.append(call_id)
            row["live"].append(call_id)
            self._save()

        try:
            call_id = await run_seed(
                self.agent_id,
                self.before if side == "before" else self.after,
                caller.spec,
                seed_id=caller.seed_id,
                purpose="test",
                meta={"proposal_id": self.id, "side": side},
                on_start=begun,
                on_call=stored,
            )
        except Exception as e:  # a call that cannot run is a call that did not pass
            logger.warning(f"[calls {self.id}] {caller.seed_id} could not run: {e}")
            row["runs"] += 1
            row["failed_checks"].append("the call could not be made")
            self.reached.add(caller.seed_id)  # nobody knows how far they would have got
        else:
            with session_scope() as s:
                self._spent(s.get(SeedRun, call_id).cost_usd)
            await self._count(row, caller, side, call_id)
        row["running"] = max(0, row["running"] - 1)  # one that can't run may never have begun
        row["live"] = [i for i in row["live"] if i not in mine]
        for t in began:
            self.began.remove(t)
        self.out["progress"]["done"] += 1
        self._save()

    def _spent(self, usd: Optional[float]) -> None:
        self.costs.append(usd)
        self.out["cost_usd"] = costs.add(*self.costs)

    async def _count(self, row: dict, caller: Caller, side: str, call_id: str, *, rehearsal: bool = False) -> None:
        # The checks of the change on both sides, so "before" shows what the new one catches.
        config = self.before if side == "before" else self.after
        found = await judging.judge_call(call_id, caller.spec, config, self.after.rules)
        self._spent(found.cost_usd)
        with session_scope() as s:
            call = trace.load_trace(s, call_id)
        if side == "after" and self._says_something(call):
            self.reached.add(caller.seed_id)
        row["runs"] += 1
        row["passed"] += found.passed
        row["call_ids"].append(call_id)
        failed = found.failed_checks
        row["calls"].append({"call_id": call_id, **found.shown(), "failed_checks": failed, "rehearsal": rehearsal})
        row["failed_checks"] += [f for f in failed if f not in row["failed_checks"]]

    async def _compare(self, row: dict) -> None:
        """Which of the problems in this caller's calls, before and after, are the same one in other words."""
        if not readers_enabled() or not row["after"] or row["after"]["passed"] == row["after"]["runs"]:
            return
        said: dict[str, str] = {}
        for call in (c for side in ("before", "after") if row[side] for c in row[side]["calls"]):
            for key, problem in zip(call["failed_checks"], call["problems"]):
                said.setdefault(key, problem["text"])
        if len(said) > 1:
            spent: list = []
            keys = list(said)
            row["same"] = [[keys[i] for i in group] for group in await judging.same(list(said.values()), spent)]
            self._spent(judging.price(spent))

    def _says_something(self, call: dict) -> bool:
        """Whether a call on the change is about it: it entered a step the change touches, or broke a check the change
        is for on a way around it. A caller who got stuck before that would have got stuck without the change too."""
        if self.changed is None or call["outcome"] == "error" or self.changed & set(call["path"]):
            return True
        ended = {"outcome": call["outcome"], "end_step": call["end_step"]}
        return any(check_trace(r, call["events"], self.after, ended).status == "violated" for r in self.rules)


def _where(before: AgentConfig, after: AgentConfig) -> Optional[set[str]]:
    """The changed steps by the names calls on the new agent use, or None: everywhere."""
    changed = changed_steps(before, after)
    ids = {n.id for n in before.nodes if changed and n.name in changed}
    return None if changed is None else changed | {n.name for n in after.nodes if n.id in ids}


def _no_runs(planned: int) -> dict:
    """`planned`: the calls wanted, reused ones included. `running`: those on the phone right now, or being judged.
    `live`: the ids of these, to follow them."""
    counts = {"planned": planned, "running": 0, "runs": 0, "passed": 0}
    return {**counts, "live": [], "call_ids": [], "failed_checks": [], "calls": []}


def _verdict(row: dict, *, reached: bool) -> str:
    before, after = row["before"], row["after"]
    good = after["passed"] == after["runs"]
    if not before or not before["runs"]:
        return "passes" if good else "fails"
    was_good = before["passed"] == before["runs"]
    if good:
        return "still_passes" if was_good else "fixed"
    if not reached:
        return "not_reached"
    if before["passed"] / before["runs"] - after["passed"] / after["runs"] >= MUCH_WORSE:
        return "regressed"
    if row["target"]:
        return "still_fails"
    return "regressed" if _new_reasons(row) else "unsteady"


def _new_reasons(row: dict) -> list[str]:
    """What went wrong in every call on the change and in none before it."""
    first = one_of(row)
    before = {first.get(f, f) for c in row["before"]["calls"] for f in c["failed_checks"]}
    every = [{first.get(f, f) for f in c["failed_checks"]} for c in row["after"]["calls"]]
    if len(every) < row["after"]["runs"]:  # one could not be made, so nobody knows about every call
        return []
    now = dict.fromkeys(first.get(f, f) for f in row["after"]["failed_checks"])
    return [f for f in now if f not in before and all(f in c for c in every)]


def _why(row: dict) -> Optional[dict]:
    """Why the calls failed, for a caller that made them fail."""
    if row["verdict"] not in ("still_fails", "regressed", "fails"):
        return None
    after, before = row["after"], row["before"]
    text = f"'{row['name']}' went well in {after['passed']} of {after['runs']} calls"
    if row["verdict"] == "regressed":
        text += f", and in {before['passed']} of {before['runs']} before the change"
        if before["passed"] < before["runs"] and (new := _new_reasons(row)):
            return _reason(f"{text}. New with the change, in every call: {'; '.join(new)}.")
    return _reason(f"{text}: {'; '.join(after['failed_checks'])}.")


# ---- telling the UI ------------------------------------------------------------------------------

_told: dict[str, str] = {}  # proposal or finding id -> what the UI was last told that an edit can change


def shown(proposal_id: str) -> dict:
    with session_scope() as s:
        return proposals.as_dict(s, proposals.get(s, proposal_id))


def announce(proposal_id: str) -> dict:
    """Tell the UI how the proposal looks now."""
    out = shown(proposal_id)
    _told[proposal_id] = _told_of(out)
    stream.publish(out["agent_id"], "proposal.updated", chat_id=out["chat_id"], proposal=out)
    if out["state"] != "checking" or not _under_way(out["gate"] or {}):
        announce_finding(out["chat_id"])  # not with every simulated call
        if out["edits"]["agent"]:
            announce_moved(out["agent_id"], kind="rules")  # a check that names what this change adds
    return out


def _under_way(gate: dict) -> bool:
    sides = [s[side] for s in gate.get("seeds", []) for side in ("before", "after") if s[side]]
    return gate.get("progress", {}).get("done", 0) > 0 or any(side["running"] for side in sides)


def _told_of(p: dict) -> str:
    if p["state"] == "applied":
        return json.dumps([p["in_draft"], p["undo"]])
    gate = p["gate"] or {}
    free = [gate.get(k) for k in ("graph", "reasons", "lint", "rules", "calls_on_older_draft")]
    return json.dumps(
        [p["clashes"], free, p["estimate"], p["uncovered"], p["needs_proposal"], p["edits"]], sort_keys=True
    )


def announce_finding(chat_id: Optional[str]) -> None:
    """A chat that looks into a finding moved on, and with it the group the finding is listed under."""
    with session_scope() as s:
        row = findings.of_chat(s, chat_id)
        out = findings.as_dict(s, row) if row else None
    if out:
        _tell_finding(out)


def _tell_finding(out: dict) -> None:
    _told[out["id"]] = out["group"]
    stream.publish(out["agent_id"], "finding.updated", chat_id=out["chat_id"], finding=out)


def draft_changed(draft: Draft, by: str, proposal_id: Optional[str] = None) -> None:
    """The draft was written: tell the UI, and send every open proposal whose checks or fit that changed, and every
    applied one that this took out of the draft or put back."""
    agent_id = draft.agent_id
    stream.publish(agent_id, "draft.changed", revision=draft.revision, by=by, proposal_id=proposal_id)
    announce_moved(agent_id)
    with session_scope() as s:  # an undo takes a fix out of the draft, a redo puts it back
        fixed = [findings.as_dict(s, f) for f in findings.list_for(s, agent_id) if f.proposal_id]
    for out in fixed:
        if _told.get(out["id"]) != out["group"]:
            _tell_finding(out)


def announce_moved(agent_id: str, kind: Optional[str] = None) -> None:
    """Send the proposals that look different from what the UI was last told: open ones, and applied ones that are no
    longer in the draft, or are again, or can no longer be undone because there is a newer version."""
    with session_scope() as s:
        now = proposals.Frozen.now(s, agent_id)

        def looks(p: Proposal) -> str:
            if p.state == "applied":
                return _told_of(
                    {
                        "state": p.state,
                        "in_draft": proposals.in_agent(s, p, now.config),
                        "undo": proposals.undo_of(s, p),
                    }
                )
            return _told_of(proposals.as_dict(s, p, now=now))

        moved = {
            p.id: look
            for p in proposals.list_for(s, agent_id)
            if p.state in (*proposals.OPEN, "applied")
            and kind in (None, p.kind)
            and _told.get(p.id) != (look := looks(p))
        }
    for one, look in moved.items():
        if _told.get(one) != look:  # announcing a change already sends the check that names what it adds
            announce(one)
