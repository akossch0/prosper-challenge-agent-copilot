# Agents, their draft and their numbered versions.

from __future__ import annotations

import json
from typing import Any, Optional

from sqlalchemy import delete, update
from sqlmodel import Session, select

from agent_builder.edit_rows import count, edit_rows, message_of
from agent_builder.schema import AgentConfig

from ..db import iso, utcnow
from ..models import (
    Agent,
    AgentVersion,
    Call,
    CallTruth,
    Chat,
    ChatItem,
    ChatRun,
    Draft,
    DraftBase,
    Event,
    Finding,
    FindingsRun,
    FindingState,
    GuidelineChat,
    Note,
    Proposal,
    ProposalVersion,
    Scenario,
    Seed,
    SeedRun,
    Turn,
    VersionAuthor,
    VersionNote,
    new_id,
)
from .config import InvalidAgent, NotFound, canonical, problem_dicts, problems_for


def create_agent(
    session: Session, config: dict | AgentConfig, *, name: Optional[str] = None, agent_id: Optional[str] = None
) -> Agent:
    """Create an agent with a draft. `name` (if given) wins over the config's name."""
    cfg = canonical(config)
    if name:
        cfg["name"] = name
    agent = Agent(id=agent_id or new_id(), name=cfg["name"])
    session.add(agent)
    session.add(Draft(agent_id=agent.id, config=cfg))
    session.flush()
    return agent


def get_agent(session: Session, agent_id: str) -> Agent:
    agent = session.get(Agent, agent_id)
    if agent is None:
        raise NotFound(f"agent {agent_id} not found")
    return agent


def get_draft(session: Session, agent_id: str) -> Draft:
    draft = session.get(Draft, agent_id)
    if draft is None:
        raise NotFound(f"draft for agent {agent_id} not found")
    return draft


def list_agents(session: Session) -> list[dict]:
    rows = []
    for agent in session.exec(select(Agent).order_by(Agent.updated_at.desc())).all():
        draft = session.get(Draft, agent.id)
        latest = latest_version(session, agent.id)
        rows.append(
            {
                "id": agent.id,
                "name": agent.name,
                "latest_version": latest.number if latest else None,
                "updated_at": iso(agent.updated_at),
                "problem_count": len(problems_for(draft.config)) if draft else 0,
            }
        )
    return rows


def rename_agent(session: Session, agent_id: str, name: str) -> Agent:
    agent = get_agent(session, agent_id)
    draft = get_draft(session, agent_id)
    agent.name = name
    agent.updated_at = utcnow()
    session.add(agent)
    _write_draft(session, draft, {**draft.config, "name": name}, draft.revision)
    return agent


def delete_agent(session: Session, agent_id: str, *, keep_chats: bool = False) -> None:
    """Hard delete with cascade: events, turns, calls, versions, draft, agent. `keep_chats` leaves the chats with their
    notes and proposals, for an agent that is made again under the same id at once (app/demo.py)."""
    get_agent(session, agent_id)
    call_ids = list(session.exec(select(Call.id).where(Call.agent_id == agent_id)).all())
    session.exec(delete(SeedRun).where(SeedRun.agent_id == agent_id))
    if call_ids:
        session.exec(delete(CallTruth).where(CallTruth.call_id.in_(call_ids)))
        session.exec(delete(Event).where(Event.call_id.in_(call_ids)))
        session.exec(delete(Turn).where(Turn.call_id.in_(call_ids)))
        session.exec(delete(Call).where(Call.id.in_(call_ids)))
    finding_ids = select(Finding.id).where(Finding.agent_id == agent_id)
    session.exec(delete(FindingState).where(FindingState.finding_id.in_(finding_ids)))
    # Before the proposals. Those that stay lose their version: the next one with its number is another.
    version_ids = select(AgentVersion.id).where(AgentVersion.agent_id == agent_id)
    for table in (ProposalVersion, VersionNote, VersionAuthor):
        session.exec(delete(table).where(table.version_id.in_(version_ids)))
    for table in (Scenario, Seed, Finding, FindingsRun, GuidelineChat):
        session.exec(delete(table).where(table.agent_id == agent_id))
    if not keep_chats:
        for table in (Note, Proposal):
            session.exec(delete(table).where(table.agent_id == agent_id))
        chat_ids = list(session.exec(select(Chat.id).where(Chat.agent_id == agent_id)).all())
        for table in (ChatItem, ChatRun):
            session.exec(delete(table).where(table.chat_id.in_(chat_ids)))
        session.exec(delete(Chat).where(Chat.agent_id == agent_id))
    session.exec(delete(AgentVersion).where(AgentVersion.agent_id == agent_id))
    session.exec(delete(DraftBase).where(DraftBase.agent_id == agent_id))
    session.exec(delete(Draft).where(Draft.agent_id == agent_id))
    session.exec(delete(Agent).where(Agent.id == agent_id))
    session.flush()


class StaleDraft(ValueError):
    """The draft moved on since the revision a write was based on, so nothing was written."""

    def __init__(self, base_revision: int, draft: Draft):
        super().__init__("The draft changed since you loaded it.")
        self.base_revision = base_revision
        self.draft = draft_dict(draft)


def save_draft(
    session: Session, agent_id: str, config: dict | AgentConfig, *, base_revision: Optional[int] = None
) -> Draft:
    """Replace the draft. The agent's name follows the config's name. With `base_revision`, only if the draft
    is still at that revision (StaleDraft otherwise)."""
    agent = get_agent(session, agent_id)
    draft = get_draft(session, agent_id)
    cfg = canonical(config)
    _write_draft(session, draft, cfg, draft.revision if base_revision is None else base_revision)
    agent.name = cfg["name"]
    agent.updated_at = draft.updated_at
    session.add(agent)
    session.flush()
    return draft


def _write_draft(session: Session, draft: Draft, config: dict, base_revision: int) -> None:
    """Compare and set in one statement: two writers that read the same revision cannot both win."""
    done = session.exec(
        update(Draft)
        .where(Draft.agent_id == draft.agent_id, Draft.revision == base_revision)
        .values(config=config, revision=base_revision + 1, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    session.refresh(draft)
    if done.rowcount != 1:
        raise StaleDraft(base_revision, draft)
    if same := _equal_version(session, draft.agent_id, config):  # restored, also by the editor, which just saves it
        _set_base(session, draft.agent_id, same)


def hold_draft(session: Session, draft: Draft) -> None:
    """Keep other writers out until this session is done, if the draft is still at this revision (StaleDraft
    otherwise). For a change that writes more than the draft."""
    done = session.exec(
        update(Draft)
        .where(Draft.agent_id == draft.agent_id, Draft.revision == draft.revision)
        .values(revision=draft.revision)
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:
        revision = draft.revision
        session.refresh(draft)
        raise StaleDraft(revision, draft)


# ---- versions -------------------------------------------------------------------------


def latest_version(session: Session, agent_id: str) -> Optional[AgentVersion]:
    return session.exec(
        select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.number.desc()).limit(1)
    ).first()


def current_version(session: Session, agent_id: str) -> Optional[int]:
    """The version the draft is based on, also after edits: the one last saved or restored."""
    base = session.get(DraftBase, agent_id)
    if base is not None:
        return base.version_number
    latest = latest_version(session, agent_id)  # no base recorded: take the latest
    return latest.number if latest else None


def _equal_version(session: Session, agent_id: str, config: dict) -> Optional[int]:
    """The version with this config. Going back makes a copy of one: then the first, which has the calls."""
    versions = session.exec(
        select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.number)
    ).all()
    cfg = canonical(config)
    return next((v.number for v in versions if _same_json(canonical(v.config), cfg)), None)


def _set_base(session: Session, agent_id: str, number: int) -> None:
    session.merge(DraftBase(agent_id=agent_id, version_number=number))
    session.flush()


def get_version(session: Session, agent_id: str, number: int) -> AgentVersion:
    version = session.exec(
        select(AgentVersion).where(AgentVersion.agent_id == agent_id, AgentVersion.number == number)
    ).first()
    if version is None:
        raise NotFound(f"agent {agent_id} has no version {number}")
    return version


def list_versions(session: Session, agent_id: str) -> list[AgentVersion]:
    get_agent(session, agent_id)
    return list(
        session.exec(
            select(AgentVersion).where(AgentVersion.agent_id == agent_id).order_by(AgentVersion.number.desc())
        ).all()
    )


def create_version(
    session: Session,
    agent_id: str,
    *,
    changes: Optional[list[dict]] = None,
    message: Optional[str] = None,
    author: str = "you",
) -> tuple[AgentVersion, bool]:
    """Snapshot the draft as the next number. Returns (version, created). `changes` are the records of what the
    copilot proposed and somebody applied since the version before (copilot.proposals.changes_since). Without a
    `message` it is worked out from the edits.

    If the draft equals the latest version, that version is returned with created=False.
    A draft with errors raises InvalidAgent: every version is runnable (drafts always save).
    """
    agent = get_agent(session, agent_id)
    draft = get_draft(session, agent_id)
    latest = latest_version(session, agent_id)
    cfg = canonical(draft.config)
    errors = [p for p in problem_dicts(cfg) if p["severity"] == "error"]
    if errors:
        raise InvalidAgent(errors)
    # Compare as JSON text: dict equality treats true and 1 (and false and 0) as equal.
    if latest is not None and _same_json(canonical(latest.config), cfg):
        return latest, False
    version = AgentVersion(
        agent_id=agent_id,
        number=(latest.number + 1) if latest else 1,
        config=cfg,
        draft_revision=draft.revision,
        changes=changes or [],
    )
    agent.updated_at = utcnow()
    session.add(version)
    session.add(agent)
    session.flush()
    _set_base(session, agent_id, _equal_version(session, agent_id, cfg))
    if message:
        set_version_message(session, version, message, author)
    return version, True


def _same_json(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def config_at(session: Session, agent_id: str, ref: str | int) -> dict:
    """The canonical config of `ref`: "draft" or a version number."""
    if ref == "draft":
        return canonical(get_draft(session, agent_id).config)
    get_agent(session, agent_id)
    return canonical(get_version(session, agent_id, int(ref)).config)


def set_seeded_note(session: Session, version: AgentVersion, text: str) -> None:
    """The message of a version that comes with the seeded data (VersionAuthor)."""
    session.merge(VersionNote(version_id=version.id, text=text))
    session.flush()


def set_version_message(session: Session, version: AgentVersion, text: str, author: str = "you") -> None:
    """Reworded, a version keeps its author."""
    set_seeded_note(session, version, text)
    if session.get(VersionAuthor, version.id) is None:
        session.add(VersionAuthor(version_id=version.id, author=author))
        session.flush()


def version_edits(session: Session, version: AgentVersion) -> Optional[dict]:
    """What it changed in the version before it, as rows. None for the first one."""
    before = session.exec(
        select(AgentVersion)
        .where(AgentVersion.agent_id == version.agent_id, AgentVersion.number < version.number)
        .order_by(AgentVersion.number.desc())
        .limit(1)
    ).first()
    return edit_rows(before.config, version.config) if before else None


def version_summary(
    session: Session,
    version: AgentVersion,
    *,
    with_config: bool = False,
    with_edits: bool = False,
    for_copilot: bool = False,
) -> dict:
    """`for_copilot`: the message without a seeded note in it."""
    note, author = session.get(VersionNote, version.id), session.get(VersionAuthor, version.id)
    if for_copilot and author is None:
        note = None
    edits = version_edits(session, version) if with_edits or note is None else None
    out = {
        "number": version.number,
        "created_at": iso(version.created_at),
        "problem_count": len(problems_for(version.config)),
        "message": note.text if note else message_of(edits) if edits else "First version",
        "author": author.author if author else "you",
        "changes": version.changes,
    }
    if with_edits:
        out["edits"] = edits
    if with_config:
        out["config"] = canonical(version.config)
    return out


def draft_edits(session: Session, agent_id: str) -> dict:
    """What is in the draft and in no version yet. `message` is what saving it would write, null when it is saved."""
    draft = canonical(get_draft(session, agent_id).config)
    latest = latest_version(session, agent_id)
    edits = edit_rows(latest.config, draft) if latest else None
    saved = latest is not None and _same_json(canonical(latest.config), draft)
    return {
        "base": latest.number if latest else None,
        "edits": edits,
        "count": count(edits) if edits else 0,
        "message": None if saved else message_of(edits) if edits else "First version",
        "errors": sum(p["severity"] == "error" for p in problem_dicts(draft)),
    }


def agent_detail(session: Session, agent_id: str) -> dict:
    agent = get_agent(session, agent_id)
    draft = get_draft(session, agent_id)
    latest = latest_version(session, agent_id)
    return {
        "agent": agent_dict(agent),
        "draft": draft_dict(draft),
        "problems": problem_dicts(draft.config),
        "latest_version": version_summary(session, latest, with_config=True) if latest else None,
        "draft_matches_latest": bool(latest and canonical(latest.config) == canonical(draft.config)),
    }


def agent_dict(agent: Agent) -> dict:
    return {
        "id": agent.id,
        "name": agent.name,
        "created_at": iso(agent.created_at),
        "updated_at": iso(agent.updated_at),
    }


def draft_dict(draft: Draft) -> dict:
    return {"config": canonical(draft.config), "updated_at": iso(draft.updated_at), "revision": draft.revision}
