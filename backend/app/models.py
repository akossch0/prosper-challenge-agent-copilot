#
# SQLModel tables.
#
# Agent configs are stored as JSON rows (the canonical AgentConfig.to_dict()
# form). Versions are immutable: nothing in store/ updates one. Deleting an
# agent hard-deletes its draft, versions and calls (store.delete_agent).
#

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, UniqueConstraint
from sqlmodel import Field, SQLModel

from .db import utcnow

CALL_SOURCES = ("test", "simulated", "mock_production")
CALL_OUTCOMES = ("completed", "hung_up", "error", "max_turns")
TURN_ROLES = ("agent", "caller")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Agent(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    name: str
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Draft(SQLModel, table=True):
    agent_id: str = Field(primary_key=True, foreign_key="agent.id")
    config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # Goes up on every write. A save or an apply names the one it started from (store.save_draft).
    revision: int = 1
    updated_at: datetime = Field(default_factory=utcnow)


class DraftBase(SQLModel, table=True):
    """The version a draft is based on: the last one it was equal to, by a save or a restore."""

    __tablename__ = "draft_base"

    agent_id: str = Field(primary_key=True, foreign_key="agent.id")
    version_number: int


class AgentVersion(SQLModel, table=True):
    __tablename__ = "agent_version"
    __table_args__ = (UniqueConstraint("agent_id", "number"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    number: int
    config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # The draft's revision it was made from, and the records of the changes applied since the version before.
    draft_revision: int = 1
    changes: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    created_at: datetime = Field(default_factory=utcnow)


class VersionNote(SQLModel, table=True):
    """What a version does, in a message. One that nobody wrote a message for has no row: it is worked out."""

    __tablename__ = "version_note"

    version_id: int = Field(primary_key=True, foreign_key="agent_version.id")
    text: str


class VersionAuthor(SQLModel, table=True):
    """Who wrote a version's message: you or copilot. A message without a row here came with the seeded data. It can
    give away what is wrong with that version, so the copilot never gets it."""

    __tablename__ = "version_author"

    version_id: int = Field(primary_key=True, foreign_key="agent_version.id")
    author: str


class Call(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    # Nullable: a starter call (example_flow.json, no agent) is not persisted, but
    # keep the column nullable so ad-hoc calls stay possible.
    agent_id: Optional[str] = Field(default=None, foreign_key="agent.id", index=True)
    version_number: Optional[int] = None
    source: str = "test"  # test | simulated | mock_production
    inputs: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    model: Optional[str] = None
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: Optional[datetime] = None
    duration_s: Optional[float] = None
    outcome: Optional[str] = None  # completed | hung_up | error | max_turns; null while live
    end_step: Optional[str] = None
    collected: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    persona: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)


class Turn(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    call_id: str = Field(foreign_key="call.id", index=True)
    seq: int
    role: str  # agent | caller
    text: str
    step: Optional[str] = None
    at: datetime = Field(default_factory=utcnow)


class Event(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    call_id: str = Field(foreign_key="call.id", index=True)
    seq: int
    type: str
    step: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    at: datetime = Field(default_factory=utcnow)


class CallTruth(SQLModel, table=True):
    """Hidden ground truth of a synthetic mock_production call (its generated defects).

    Kept out of the Call row so no API response the UI uses can carry it.
    """

    call_id: str = Field(foreign_key="call.id", primary_key=True)
    truth: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)


class Scenario(SQLModel, table=True):
    """A stored caller brief plus its expectations. Same shape as a
    harness/personas/*.json file; the files seed this table with the baselines."""

    id: str = Field(default_factory=new_id, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    name: str = ""
    brief: str = ""
    record_id: Optional[str] = None
    max_turns: int = 12
    expect: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    meta: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)  # description, provenance
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ConfigSnapshot(SQLModel, table=True):
    """An agent that calls ran on without being a saved version (a proposal, the draft). Kept so those calls
    can still be read and checked later. Keyed by what the runtime sees (store.config_hash)."""

    __tablename__ = "config_snapshot"

    hash: str = Field(primary_key=True)
    config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)


class Seed(SQLModel, table=True):
    """Who a simulated caller is, what they want and what they know. It names no steps to follow, so it runs
    on any version of the agent; code judges the call (harness/seeds.py)."""

    id: str = Field(default_factory=new_id, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    name: str = ""
    caller: str = ""
    goal: str = ""
    facts: dict[str, str] = Field(default_factory=dict, sa_type=JSON)
    record_id: Optional[str] = None
    max_turns: int = 14
    expect: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    created_by: str = "user"  # seed | copilot | user
    # False: written by the copilot for a proposal, and not saved until somebody applies that and keeps it.
    kept: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class SeedRun(SQLModel, table=True):
    """One simulated call of a seed on a config, so runs on an unchanged base are not paid for twice.
    The verdict is not stored: it is worked out from the call, against the rules asked about."""

    __tablename__ = "seed_run"

    call_id: str = Field(foreign_key="call.id", primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    config_hash: str = Field(index=True)
    seed_hash: str
    seed_id: Optional[str] = Field(default=None, index=True)
    purpose: str = "test"  # test (a change) | rehearsal (the copilot, on the way) | list (the Test callers list)
    cost_usd: Optional[float] = None
    created_at: datetime = Field(default_factory=utcnow)


class Note(SQLModel, table=True):
    """Raw context as somebody pasted it. Only ever added."""

    id: str = Field(default_factory=new_id, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    title: str = ""
    text: str = ""
    created_at: datetime = Field(default_factory=utcnow)


PROPOSAL_KINDS = ("graph", "rules", "guidelines", "build", "change", "restore")
PROPOSAL_STATES = ("building", "checking", "ready", "applied", "discarded", "replaced")


class Proposal(SQLModel, table=True):
    """A change somebody can apply to the draft: typed ops on one draft revision (copilot/proposals.py)."""

    id: str = Field(default_factory=lambda: f"p_{new_id()}", primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    chat_id: Optional[str] = Field(default=None, index=True)
    kind: str
    title: str = ""
    effect: str = ""
    trade_off: str = ""
    why: str = ""  # one sentence for the version record: the problem it solves
    state: str = "building"
    base_revision: int
    depends_on: Optional[str] = None  # the rule proposal this one was tested together with
    ops: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    op_lines: list[str] = Field(default_factory=list, sa_type=JSON)
    # The draft it was made on, as it was when the copilot's turn began. Once applied: the draft it went into.
    draft_config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    # What the ops turn what into: base_config is that draft with the rule change it depends on.
    base_config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    config: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    seed_ids: list[str] = Field(default_factory=list, sa_type=JSON)  # the target seeds
    rule_ids: list[str] = Field(default_factory=list, sa_type=JSON)  # the target rules
    evidence: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    # The test calls (gate.py). Lint and the graph check are not stored: checks.py works them out when asked.
    gate: Optional[dict[str, Any]] = Field(default=None, sa_type=JSON)
    record: Optional[dict[str, Any]] = Field(default=None, sa_type=JSON)  # what was known when it was applied
    applied_revision: Optional[int] = None
    replaced_by: Optional[str] = None
    # Things the user had just edited that this one changes all the same (copilot/edits.py entries).
    changes_your_edits: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class ProposalVersion(SQLModel, table=True):
    """The version that applying a proposal made."""

    __tablename__ = "proposal_version"

    proposal_id: str = Field(primary_key=True, foreign_key="proposal.id")
    version_id: int = Field(foreign_key="agent_version.id", index=True)
    back_to: Optional[int] = None  # the number of the version the draft was before, if it was one


# What a person said about it. Everything else is worked out (copilot/findings.py).
FINDING_STATUSES = ("open", "resolved", "dismissed")


class Finding(SQLModel, table=True):
    """A check that production calls broke (copilot/findings.py). One row per `key`, kept up to date."""

    id: str = Field(default_factory=lambda: f"f_{new_id()}", primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    detector: str = "broken_guideline"  # the one kind there is
    key: str
    title: str = ""
    detail: str = ""
    status: str = "open"
    count: int = 0
    of: int = 0
    calls: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    step_ids: list[str] = Field(default_factory=list, sa_type=JSON)
    transition_ids: list[str] = Field(default_factory=list, sa_type=JSON)
    guideline_id: Optional[str] = None
    rule_id: Optional[str] = None
    chat_id: Optional[str] = Field(default=None, index=True)
    proposal_id: Optional[str] = None  # the change that was applied for it
    applied_at: Optional[datetime] = None
    since_fix: Optional[dict[str, int]] = Field(default=None, sa_type=JSON)
    came_back: bool = False
    first_seen: datetime = Field(default_factory=utcnow)
    last_seen: datetime = Field(default_factory=utcnow)


class FindingState(SQLModel, table=True):
    """The rest of what is kept about a finding. A table of its own, so that a database in use opens without a reseed:
    `create_all` adds tables, never columns."""

    __tablename__ = "finding_state"

    finding_id: str = Field(primary_key=True, foreign_key="finding.id")
    found: bool = True  # by the last run
    of: dict[str, int] = Field(default_factory=dict, sa_type=JSON)  # version -> its calls it could have happened in
    closed_at: Optional[datetime] = None  # when a person marked it done, and the calls that had shown it by then
    closed_calls: list[str] = Field(default_factory=list, sa_type=JSON)


class FindingsRun(SQLModel, table=True):
    """One time the calls were checked against the guidelines."""

    __tablename__ = "detector_run"

    id: Optional[int] = Field(default=None, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    at: datetime = Field(default_factory=utcnow)
    calls: int = 0
    versions: list[int] = Field(default_factory=list, sa_type=JSON)
    found: int = 0


class Chat(SQLModel, table=True):
    id: str = Field(default_factory=new_id, primary_key=True)
    agent_id: str = Field(foreign_key="agent.id", index=True)
    title: str = ""
    pinned: bool = False
    model: str
    # The runtime's own message history, opaque to everything but the adapter that wrote it.
    history: list[Any] = Field(default_factory=list, sa_type=JSON)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class GuidelineChat(SQLModel, table=True):
    """The chat in which the copilot checks a guideline line by reading calls. The line lives in the agent's document."""

    __tablename__ = "guideline_chat"

    agent_id: str = Field(foreign_key="agent.id", primary_key=True)
    guideline_id: str = Field(primary_key=True)
    chat_id: str = Field(foreign_key="chat.id", index=True)


RUN_STATUSES = ("running", "done", "stopped", "limit", "error")


class ChatRun(SQLModel, table=True):
    """One copilot turn."""

    __tablename__ = "chat_run"

    id: str = Field(default_factory=new_id, primary_key=True)
    chat_id: str = Field(foreign_key="chat.id", index=True)
    status: str = "running"
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: Optional[datetime] = None
    tool_calls: int = 0
    error: Optional[dict[str, Any]] = Field(default=None, sa_type=JSON)
    usage: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)


class ChatItem(SQLModel, table=True):
    """One line of a chat: what the user said, what the copilot said, a tool call or a notice."""

    __tablename__ = "chat_item"

    id: str = Field(default_factory=new_id, primary_key=True)
    chat_id: str = Field(foreign_key="chat.id", index=True)
    run_id: Optional[str] = None
    order: int
    type: str  # user | text | tool | notice
    data: dict[str, Any] = Field(default_factory=dict, sa_type=JSON)
    at: datetime = Field(default_factory=utcnow)


BATCH_STATUSES = ("running", "done", "error")
ITEM_STATUSES = ("pending", "running", "done")


class BatchRun(SQLModel, table=True):
    """A set of scenario runs (scenarios x versions). `items` is updated as each finishes."""

    __tablename__ = "batch_run"

    id: str = Field(default_factory=new_id, primary_key=True)
    status: str = "running"  # running | done | error
    model: Optional[str] = None  # agent model override, null = each agent's own
    items: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSON)
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = None
