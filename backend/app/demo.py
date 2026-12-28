#
# The demo menu: put the seeded clinic scheduler back to how it starts, and bring in an agent that the copilot has
# finished building from the notes in data/clinic-notes/lakeside-short/.
#
#   start_over(session)      # version 3, its calls, nothing found or proposed yet. Its chats stay
#   finished_build(session)  # that agent and its chat, imported when there is no unused copy
#   finished_fix(session)    # the clinic scheduler as it starts, with a chat whose change waits to be applied
#
# Both are real runs.
#

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from sqlalchemy import text, update
from sqlmodel import Session, select

from . import store
from .db import utcnow
from .models import (
    Agent,
    AgentVersion,
    Call,
    Chat,
    ChatItem,
    ChatRun,
    ConfigSnapshot,
    Draft,
    Event,
    Note,
    Proposal,
    Seed,
    SeedRun,
    Turn,
    new_id,
)
from .seed import seed_agent
from .settings import REPO_DIR

AGENT_ID = "clinic_scheduler"
SEEDED_VERSION = 3  # its newest in the demo's call set
BUILD = REPO_DIR / "data" / "demo" / "lakeside-build.json"
BUILD_ID = "lakeside_"  # what the ids of its copies start with
FIX = REPO_DIR / "data" / "demo" / "scheduler-fix.json"
FIX_CHAT = "fixed_"  # what the ids of its chats start with
# In the order they can be inserted: a row after what it points at.
BUILD_TABLES = (Agent, Draft, Note, Seed, ConfigSnapshot, Call, Turn, Event, SeedRun, Chat, ChatRun, ChatItem, Proposal)


def start_over(session: Session) -> None:
    """The demo's agent as it is after seeding. Its chats stay to be read, with the changes proposed in them: the open
    ones are discarded. Its test calls, versions, callers and findings go."""
    draft = session.get(Draft, AGENT_ID)
    if draft is not None:
        revision = draft.revision
        open_ = Proposal.state.in_(("building", "checking", "ready"))
        session.exec(update(Proposal).where(Proposal.agent_id == AGENT_ID, open_).values(state="discarded"))
        # The chats point at the agent, which is back in a moment. Counts only once a write has begun.
        session.exec(text("PRAGMA defer_foreign_keys=ON"))
        store.delete_agent(session, AGENT_ID, keep_chats=True)
        session.expire_all()
    else:
        revision = 0
    seed_agent(session, AGENT_ID)
    # Revisions go on from where they were, so nothing from before counts as made on the new draft.
    fresh = session.get(Draft, AGENT_ID)
    fresh.revision += revision
    session.add(fresh)
    for version in session.exec(select(AgentVersion).where(AgentVersion.agent_id == AGENT_ID)).all():
        version.draft_revision += revision
        session.add(version)
    session.flush()


def finished_build(session: Session) -> dict[str, str]:
    """That agent and its chat. A copy that has been used stays as it is, and a fresh one comes in."""
    data = _read(BUILD)
    for agent in session.exec(select(Agent).where(Agent.id.startswith(BUILD_ID)).order_by(Agent.id.desc())).all():
        if _untouched(session, agent.id, data):
            break
    else:
        agent = session.get(Agent, _import(session, data)["agent"][0]["id"])
    chat = session.exec(select(Chat).where(Chat.agent_id == agent.id).order_by(Chat.created_at)).first()
    return {"agent_id": agent.id, "chat_id": chat.id}


def finished_fix(session: Session) -> dict[str, str]:
    """Starts the agent over, and puts a finished chat on it. While nothing was done to the last one, that is it."""
    chat = _open_fix(session)
    if chat is None or in_use(session):
        start_over(session)
        # A copy nobody wrote in is only in the way of the next.
        items = len(_read(FIX)["chat_item"])
        for old in session.exec(select(Chat).where(Chat.id.startswith(FIX_CHAT))).all():
            if len(session.exec(select(ChatItem.id).where(ChatItem.chat_id == old.id)).all()) == items:
                for table in (ChatItem, ChatRun):
                    for row in session.exec(select(table).where(table.chat_id == old.id)).all():
                        session.delete(row)
                session.flush()
                session.delete(old)
        session.flush()
        _import(session, _read(FIX))
        chat = _open_fix(session)
        for proposal in session.exec(select(Proposal).where(Proposal.chat_id == chat.id)).all():
            proposal.base_revision = store.get_draft(session, AGENT_ID).revision
            session.add(proposal)
        session.flush()
    return {"agent_id": AGENT_ID, "chat_id": chat.id}


def in_use(session: Session) -> bool:
    """Whether starting over takes something away: an edit, a later version, a call, a caller."""
    if session.get(Agent, AGENT_ID) is None:
        return False
    versions = session.exec(select(AgentVersion).where(AgentVersion.agent_id == AGENT_ID)).all()
    chat = _open_fix(session)
    calls = session.exec(select(Call.id).where(Call.agent_id == AGENT_ID, Call.source != "mock_production")).all()
    seeds = session.exec(select(Seed).where(Seed.agent_id == AGENT_ID, Seed.created_by != "seed")).all()
    newest = max(versions, key=lambda v: v.number)
    return (
        newest.number > SEEDED_VERSION
        or store.config_hash(store.get_draft(session, AGENT_ID).config) != store.config_hash(newest.config)
        or len(calls) > (len(_read(FIX)["call"]) if chat else 0)
        or len(seeds) > (len(_read(FIX)["seed"]) if chat else 0)
    )


def _open_fix(session: Session) -> Optional[Chat]:
    """The finished chat that is on the agent, if its change still waits as it came."""
    data = _read(FIX)
    ready = select(Proposal).where(
        Proposal.agent_id == AGENT_ID, Proposal.state == "ready", Proposal.chat_id.startswith(FIX_CHAT)
    )
    for proposal in session.exec(ready).all():
        items = session.exec(select(ChatItem.id).where(ChatItem.chat_id == proposal.chat_id)).all()
        if len(items) == len(data["chat_item"]) and len(proposal.ops) == len(data["proposal"][0]["ops"]):
            return session.get(Chat, proposal.chat_id)
    return None


def _untouched(session: Session, agent_id: str, data: dict[str, list[dict]]) -> bool:
    chats = session.exec(select(Chat.id).where(Chat.agent_id == agent_id)).all()
    items = session.exec(select(ChatItem.id).where(ChatItem.chat_id.in_(chats))).all()
    ready = session.exec(select(Proposal.id).where(Proposal.agent_id == agent_id, Proposal.state == "ready")).all()
    draft = store.get_draft(session, agent_id)
    return (
        draft.revision == data["draft"][0]["revision"]
        and len(items) == len(data["chat_item"])
        and len(ready) == sum(p["state"] == "ready" for p in data["proposal"])
    )


def _import(session: Session, data: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """A copy under ids of its own, and its rows."""
    raw = json.dumps(data)
    for table in BUILD_TABLES:
        for id_ in {row["id"] for row in data.get(table.__tablename__, []) if "id" in row}:
            kind = id_[: id_.rfind("_") + 1]  # "p_" and "sd_" stay: the chat knows an id by them
            raw = raw.replace(
                id_, f"{BUILD_ID}{int(utcnow().timestamp() * 1000)}" if table is Agent else kind + new_id()
            )
    fresh = json.loads(raw)
    for table in BUILD_TABLES:
        for row in fresh.get(table.__tablename__, []):
            if table is ConfigSnapshot and session.get(ConfigSnapshot, row["hash"]) is not None:
                continue
            session.add(table.model_validate(row))
        session.flush()
    return fresh


def _read(file: Path) -> dict[str, list[dict]]:
    if not file.exists():
        raise store.NotFound("there is no finished build")
    return json.loads(file.read_text())
