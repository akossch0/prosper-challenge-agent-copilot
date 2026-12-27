#
# Calls the saved callers already made on a seeded agent (data/seed-calls/<agent>.json).
# Importing them gives the gate its "before" numbers without paying for the
# same calls in every fresh database. They keep the date they were made.
#
# A call is only taken over when the seeded agent and the caller are exactly what it was made with
# (config_hash, seed_hash). After any change to either, the gate measures again by itself.
#

from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from sqlmodel import Session

from agent_builder.schema import AgentConfig
from harness.seeds import seed_hash, spec_of

from . import store
from .models import Call, Event, SeedRun, Turn
from .settings import REPO_DIR, synthetic_enabled

FOLDER = REPO_DIR / "data" / "seed-calls"


def import_seed_calls(session: Session, agent_id: str) -> int:
    """Returns how many calls were taken over."""
    path = FOLDER / f"{agent_id}.json"
    if not synthetic_enabled() or not path.exists():
        return 0
    config = AgentConfig.from_dict(store.get_version(session, agent_id, 1).config)
    key = store.save_snapshot(session, config)
    seeds = {seed.id: seed_hash(spec_of(seed)) for seed in store.list_seeds(session, agent_id)}
    count = 0
    for row in json.loads(path.read_text()):
        call = row["call"]
        same = row["config_hash"] == key and seeds.get(row["seed_id"]) == row["seed_hash"]
        if not same or session.get(Call, call["id"]) is not None:
            continue
        session.add(
            Call(
                **{k: call[k] for k in ("id", "model", "duration_s", "outcome", "end_step", "collected", "meta")},
                started_at=_at(call["started_at"]),
                ended_at=_at(call["ended_at"]),
                agent_id=agent_id,
                source="simulated",
                persona=row["seed_id"],
            )
        )
        session.flush()  # the rows below point at it
        for t in row["turns"]:
            session.add(Turn(call_id=call["id"], **{**t, "at": _at(t["at"])}))
        for e in row["events"]:
            session.add(Event(call_id=call["id"], **{**e, "at": _at(e["at"])}))
        session.add(
            SeedRun(
                call_id=call["id"],
                agent_id=agent_id,
                config_hash=key,
                seed_hash=row["seed_hash"],
                cost_usd=row["cost_usd"],
                seed_id=row["seed_id"],
                purpose="test",
                created_at=_at(call["started_at"]),
            )
        )
        count += 1
    session.flush()
    return count


def _at(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None
