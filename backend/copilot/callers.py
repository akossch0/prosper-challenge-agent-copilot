#
# The Test callers list: the saved callers, each with their latest call, and running them on the draft. While a proposed
# change is showing it is about that change: the callers written for it are in it too, and they call it.
#

from __future__ import annotations

from typing import Optional

from loguru import logger
from sqlmodel import Session, select

from agent_builder.schema import AgentConfig
from app import store, tasks, trace
from app.db import iso, session_scope
from app.models import Call, Proposal, Seed, SeedRun
from harness.seeds import run_seed, spec_of

from . import judging, proposals, stream

# (seed id, the change they call or None for the draft) -> their call, once that has started
_calling: dict[tuple[str, Optional[str]], Optional[str]] = {}


def as_dict(session: Session, seed: Seed, change: Optional[Proposal] = None) -> dict:
    return {**store.seed_dict(seed), "last_run": _last_run(session, seed, change)}


def list_for(session: Session, agent_id: str, proposal_id: Optional[str] = None) -> list[dict]:
    change = _change(session, agent_id, proposal_id)
    seeds = store.list_seeds(session, agent_id, also=change.seed_ids if change else ())
    return [as_dict(session, seed, change) for seed in seeds]


def _change(session: Session, agent_id: str, proposal_id: Optional[str]) -> Optional[Proposal]:
    if proposal_id is None:
        return None
    change = proposals.get(session, proposal_id)
    if change.agent_id != agent_id:
        raise store.NotFound(f"proposal {proposal_id} not found")
    return change


def _agent_now(session: Session, agent_id: str, change: Optional[Proposal]) -> AgentConfig:
    """What they call: the draft, or the change on top of it."""
    if change is None:
        return AgentConfig.from_dict(store.get_draft(session, agent_id).config)
    return AgentConfig.from_dict(proposals.fit(session, change).config or change.config)


def _latest(session: Session, seed: Seed, change: Optional[Proposal]) -> Optional[SeedRun]:
    """Their latest call from the list. On a change, none once its own test calls are newer: those are on its card."""
    runs = select(SeedRun).where(SeedRun.agent_id == seed.agent_id, SeedRun.seed_id == seed.id)
    runs = runs.order_by(SeedRun.created_at.desc())
    if change is None:
        return session.exec(runs.where(SeedRun.purpose == "list").limit(1)).first()
    of_change = Call.meta["proposal_id"].as_string() == change.id
    runs = runs.join(Call, Call.id == SeedRun.call_id).where(of_change, SeedRun.purpose.in_(("change", "test")))
    for run in session.exec(runs):
        if run.purpose == "change":
            return run
        if store.get_call(session, run.call_id).meta.get("side") == "after":
            return None
    return None


def _last_run(session: Session, seed: Seed, change: Optional[Proposal]) -> Optional[dict]:
    """The latest call from the list, judged by the checks the agent they call has now."""
    key = (seed.id, change.id if change else None)
    live = {"running": key in _calling, "live_call_id": _calling.get(key)}
    run = _latest(session, seed, change)
    if run is None:
        empty = {"call_id": None, "passed": None, "problems": [], "remarks": [], "read": False}
        empty |= {"failed_checks": [], "at": None, "on_draft": False}
        return {**empty, **live} if live["running"] else None
    call = store.get_call(session, run.call_id)
    now = _agent_now(session, seed.agent_id, change)
    ran_on = AgentConfig.from_dict(store.call_config(session, call))
    found = judging.verdict(call, trace.load_trace(session, call.id), spec_of(seed), ran_on, now.rules)
    return {
        "call_id": call.id,
        **found.shown(),
        "failed_checks": found.failed_checks,
        "at": iso(call.started_at),
        "on_draft": run.config_hash == store.config_hash(now),
        **live,
    }


def run(
    agent_id: str, seed_ids: Optional[list[str]] = None, *, listed: bool = False, proposal_id: Optional[str] = None
) -> list[dict]:
    """Have callers call the draft, or an open change on it, once each, in the background. Those already on the phone
    are left alone. What the change's card says stays that of its own test calls.
    `listed`: these are test calls like those a person makes, and show in the lists of calls."""
    with session_scope() as s:
        change = _change(s, agent_id, proposal_id)
        if change:
            proposals.can_call(s, change)
        config = _agent_now(s, agent_id, change)
        seeds = store.list_seeds(s, agent_id, also=change.seed_ids if change else ())
        unknown = set(seed_ids or []) - {x.id for x in seeds}
        if unknown:
            raise store.NotFound(f"seed {', '.join(sorted(unknown))} not found")
        problems = [p for p in store.problem_dicts(config.to_dict()) if p["severity"] == "error"]
        if problems:
            raise store.InvalidAgent(problems)
        chosen = [x for x in seeds if (not seed_ids or x.id in seed_ids) and (x.id, proposal_id) not in _calling]
    for seed in chosen:
        _calling[(seed.id, proposal_id)] = None
        work = _call(agent_id, config, seed, listed, proposal_id)
        tasks.spawn(work, name=f"caller-{seed.id}", kind="callers")
    return [announce(seed.id, proposal_id) for seed in chosen]


async def _call(
    agent_id: str, config: AgentConfig, seed: Seed, listed: bool, proposal_id: Optional[str] = None
) -> None:
    key = (seed.id, proposal_id)

    def started(call_id: str) -> None:
        _calling[key] = call_id
        announce(*key)

    try:
        meta = {"proposal_id": proposal_id} if proposal_id else {"on_draft": True} if listed else None
        purpose = "change" if proposal_id else "list"
        spec = spec_of(seed)
        call_id = await run_seed(agent_id, config, spec, seed_id=seed.id, purpose=purpose, meta=meta, on_call=started)
        await judging.judge_call(call_id, spec, config, config.rules)
    except Exception as e:  # the list shows the call before it, and the button is there again
        logger.warning(f"[callers] {seed.id} could not call: {e}")
    finally:
        _calling.pop(key, None)
        announce(*key)


def announce(seed_id: str, proposal_id: Optional[str] = None) -> Optional[dict]:
    """Tell the UI how a saved caller looks now, also a new one. `proposal_id`: how they look beside that change."""
    with session_scope() as s:
        seed = s.get(Seed, seed_id)
        if seed is None:  # removed while it called
            return None
        out = as_dict(s, seed, s.get(Proposal, proposal_id) if proposal_id else None)
    stream.publish(out["agent_id"], "seed.updated", seed=out, proposal_id=proposal_id)
    return out
