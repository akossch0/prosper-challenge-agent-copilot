#
# The Test callers list: the saved callers, each with their latest call, and running them on the draft.
#

from __future__ import annotations

from typing import Optional

from loguru import logger
from sqlmodel import Session, select

from agent_builder.schema import AgentConfig
from app import store, tasks, trace
from app.db import iso, session_scope
from app.models import Seed, SeedRun
from harness.seeds import run_seed, spec_of

from . import judging, stream

_calling: dict[str, Optional[str]] = {}  # seed id -> its call, once that has started


def as_dict(session: Session, seed: Seed) -> dict:
    return {**store.seed_dict(seed), "last_run": _last_run(session, seed)}


def list_for(session: Session, agent_id: str) -> list[dict]:
    return [as_dict(session, seed) for seed in store.list_seeds(session, agent_id)]


def _last_run(session: Session, seed: Seed) -> Optional[dict]:
    """The latest call from the list, judged by the checks the draft has now."""
    live = {"running": seed.id in _calling, "live_call_id": _calling.get(seed.id)}
    run = session.exec(
        select(SeedRun)
        .where(SeedRun.agent_id == seed.agent_id, SeedRun.seed_id == seed.id, SeedRun.purpose == "list")
        .order_by(SeedRun.created_at.desc())
        .limit(1)
    ).first()
    if run is None:
        empty = {"call_id": None, "passed": None, "problems": [], "remarks": [], "read": False}
        empty |= {"failed_checks": [], "at": None, "on_draft": False}
        return {**empty, **live} if live["running"] else None
    call = store.get_call(session, run.call_id)
    draft = AgentConfig.from_dict(store.get_draft(session, seed.agent_id).config)
    ran_on = AgentConfig.from_dict(store.call_config(session, call))
    found = judging.verdict(call, trace.load_trace(session, call.id), spec_of(seed), ran_on, draft.rules)
    return {
        "call_id": call.id,
        **found.shown(),
        "failed_checks": found.failed_checks,
        "at": iso(call.started_at),
        "on_draft": run.config_hash == store.config_hash(draft),
        **live,
    }


def run(agent_id: str, seed_ids: Optional[list[str]] = None, *, listed: bool = False) -> list[dict]:
    """Have callers call the draft, once each, in the background. Those already on the phone are left alone.
    `listed`: these are test calls like those a person makes, and show in the lists of calls."""
    with session_scope() as s:
        config = AgentConfig.from_dict(store.get_draft(s, agent_id).config)
        seeds = store.list_seeds(s, agent_id)
        unknown = set(seed_ids or []) - {x.id for x in seeds}
        if unknown:
            raise store.NotFound(f"seed {', '.join(sorted(unknown))} not found")
        problems = [p for p in store.problem_dicts(config.to_dict()) if p["severity"] == "error"]
        if problems:
            raise store.InvalidAgent(problems)
        chosen = [x for x in seeds if (not seed_ids or x.id in seed_ids) and x.id not in _calling]
    for seed in chosen:
        _calling[seed.id] = None
        tasks.spawn(_call(agent_id, config, seed, listed), name=f"caller-{seed.id}", kind="callers")
    return [announce(seed.id) for seed in chosen]


async def _call(agent_id: str, config: AgentConfig, seed: Seed, listed: bool) -> None:
    def started(call_id: str) -> None:
        _calling[seed.id] = call_id
        announce(seed.id)

    try:
        meta = {"on_draft": True} if listed else None
        spec = spec_of(seed)
        call_id = await run_seed(agent_id, config, spec, seed_id=seed.id, purpose="list", meta=meta, on_call=started)
        await judging.judge_call(call_id, spec, config, config.rules)
    except Exception as e:  # the list shows the call before it, and the button is there again
        logger.warning(f"[callers] {seed.id} could not call: {e}")
    finally:
        _calling.pop(seed.id, None)
        announce(seed.id)


def announce(seed_id: str) -> Optional[dict]:
    """Tell the UI how a saved caller looks now, also a new one."""
    with session_scope() as s:
        seed = s.get(Seed, seed_id)
        if seed is None:  # removed while it called
            return None
        out = as_dict(s, seed)
    stream.publish(out["agent_id"], "seed.updated", seed=out)
    return out
