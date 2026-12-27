# Seeds (simulated callers), the calls they made on a config, and raw notes.

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import Optional

from sqlmodel import Session, select

from ..db import iso
from ..models import Note, Seed, SeedRun, new_id
from .agents import get_agent
from .config import NotFound

SEED_FIELDS = ("name", "caller", "goal", "facts", "record_id", "max_turns", "expect")


def create_seed(
    session: Session,
    agent_id: str,
    data: dict,
    *,
    created_by: str = "user",
    seed_id: Optional[str] = None,
    kept: bool = True,
) -> Seed:
    """`data` has SEED_FIELDS, already checked (harness.seeds.SeedSpec)."""
    get_agent(session, agent_id)
    seed = Seed(
        id=seed_id or f"sd_{new_id()}",
        agent_id=agent_id,
        created_by=created_by,
        kept=kept,
        **{k: data[k] for k in SEED_FIELDS if k in data},
    )
    session.add(seed)
    session.flush()
    return seed


def copy_seeds(session: Session, from_agent_id: str, to_agent_id: str) -> int:
    """Give an agent its own copies of another's seeds, in the same order. Returns how many."""
    rows = list_seeds(session, from_agent_id)
    for i, row in enumerate(rows):
        data = {k: deepcopy(getattr(row, k)) for k in SEED_FIELDS}
        create_seed(session, to_agent_id, data, created_by=row.created_by, seed_id=f"sd_{to_agent_id}_{i:03d}")
    return len(rows)


def get_seed(session: Session, seed_id: str) -> Seed:
    seed = session.get(Seed, seed_id)
    if seed is None:
        raise NotFound(f"seed {seed_id} not found")
    return seed


def list_seeds(session: Session, agent_id: str, *, also: Sequence[str] = ()) -> list[Seed]:
    """The agent's saved callers, and those in `also` that a proposal brought and nobody has kept yet."""
    get_agent(session, agent_id)
    rows = session.exec(select(Seed).where(Seed.agent_id == agent_id).order_by(Seed.created_at, Seed.id)).all()
    return [r for r in rows if r.kept or r.id in also]


def delete_seed(session: Session, seed_id: str) -> None:
    session.delete(get_seed(session, seed_id))
    session.flush()


def seed_dict(seed: Seed) -> dict:
    return {
        "id": seed.id,
        "agent_id": seed.agent_id,
        **{k: getattr(seed, k) for k in SEED_FIELDS},
        "created_by": seed.created_by,
        "created_at": iso(seed.created_at),
    }


def add_seed_run(
    session: Session,
    *,
    call_id: str,
    agent_id: str,
    config_hash: str,
    seed_hash: str,
    cost_usd: Optional[float],
    seed_id: Optional[str] = None,
    purpose: str = "test",
) -> SeedRun:
    run = SeedRun(
        call_id=call_id,
        agent_id=agent_id,
        config_hash=config_hash,
        seed_hash=seed_hash,
        cost_usd=cost_usd,
        seed_id=seed_id,
        purpose=purpose,
    )
    session.add(run)
    session.flush()
    return run


def seed_runs(
    session: Session, *, agent_id: str, config_hash: str, seed_hash: str, purpose: Optional[str] = None
) -> list[str]:
    """The calls this seed already made on this config, oldest first."""
    query = select(SeedRun.call_id).where(
        SeedRun.agent_id == agent_id, SeedRun.config_hash == config_hash, SeedRun.seed_hash == seed_hash
    )
    if purpose is not None:
        query = query.where(SeedRun.purpose == purpose)
    return list(session.exec(query.order_by(SeedRun.created_at)).all())


# ---- raw notes ------------------------------------------------------------------------


def add_note(session: Session, agent_id: str, *, title: str, text: str) -> Note:
    get_agent(session, agent_id)
    note = Note(agent_id=agent_id, title=title, text=text)
    session.add(note)
    session.flush()
    return note


def get_note(session: Session, note_id: str) -> Note:
    note = session.get(Note, note_id)
    if note is None:
        raise NotFound(f"note {note_id} not found")
    return note


def list_notes(session: Session, agent_id: str) -> list[Note]:
    get_agent(session, agent_id)
    return list(session.exec(select(Note).where(Note.agent_id == agent_id).order_by(Note.created_at)).all())


def note_dict(note: Note, *, with_text: bool = True) -> dict:
    out = {"id": note.id, "agent_id": note.agent_id, "title": note.title, "chars": len(note.text)}
    if with_text:
        out["text"] = note.text
    return {**out, "created_at": iso(note.created_at)}
