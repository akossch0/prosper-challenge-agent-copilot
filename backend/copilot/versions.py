#
# The versions that applying, undoing and restoring make.
#
#   before = save_edits(session, agent_id)      # edits that are in no version yet get one of their own
#   ... write the draft ...
#   put = make(session, before, message)        # and a version of what is in it now
#   go_back(session, agent_id, config, number)  # all of it, for a restore and an undo
#
# An agent with errors can be a draft but not a version. That never stops anybody: the version is left out, and
# `Put.skipped` says so.
#

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session

from agent_builder.edit_rows import count, edit_rows
from app import store
from app.models import AgentVersion, Draft

from . import proposals


@dataclass
class Before:
    """The draft before it is written over."""

    agent_id: str
    number: Optional[int]  # the version it is, None when it can't be one
    saved: Optional[int]  # that number, when it was made just now
    lost: Optional[str]  # what to say when edits in it are in no version


@dataclass
class Put:
    """What was written: the draft, and the versions made of it."""

    draft: Draft
    version: Optional[AgentVersion]
    saved_before: Optional[int]
    skipped: Optional[str]


def save_edits(session: Session, agent_id: str) -> Before:
    latest = store.latest_version(session, agent_id)
    draft = store.get_draft(session, agent_id)
    if latest and not count(edit_rows(latest.config, draft.config)):  # a moved step alone is no version
        return Before(agent_id, latest.number, None, None)
    if not draft.config["nodes"]:
        return Before(agent_id, None, None, None if latest is None else "The empty draft before it is in no version.")
    try:
        version, _ = store.create_version(session, agent_id, changes=proposals.changes_since(session, agent_id))
    except store.InvalidAgent:
        return Before(agent_id, None, None, "Your edits before it had errors, so they are in no version of their own.")
    return Before(agent_id, version.number, version.number, None)


def make(session: Session, before: Before, message: str, *, author: str = "you") -> Put:
    agent_id = before.agent_id
    changes = proposals.changes_since(session, agent_id)
    version, skipped = None, before.lost
    try:
        made, created = store.create_version(session, agent_id, changes=changes, message=message, author=author)
        if created:
            version = made
        else:
            skipped = f"No new version: this is version {made.number}."
    except store.InvalidAgent as e:
        n = len(e.problems)
        errors = "an error" if n == 1 else f"{n} errors"
        skipped = f"No version was made, because the draft has {errors}. {e.problems[0]['message']}"
    return Put(store.get_draft(session, agent_id), version, before.saved, skipped)


def go_back(session: Session, agent_id: str, config: dict, number: Optional[int]) -> Put:
    """Put an earlier agent back into the draft. `number`: the version it is, None when it never was one."""
    draft = store.get_draft(session, agent_id)
    store.hold_draft(session, draft)
    if store.canonical(draft.config) == store.canonical(config):  # already there, so nothing is written over
        before = Before(agent_id, number, None, None)
        latest = store.latest_version(session, agent_id)
        if latest and store.canonical(latest.config) == store.canonical(config):
            return Put(draft, None, None, None)
    else:
        before = save_edits(session, agent_id)
        store.save_draft(session, agent_id, config, base_revision=draft.revision)
    return make(session, before, f"Back to v{number}" if number else "Back to the draft before the change")


def as_dict(session: Session, put: Put) -> dict[str, Any]:
    return {
        "draft": store.draft_dict(put.draft),
        "problems": store.problem_dicts(put.draft.config),
        "version": store.version_summary(session, put.version) if put.version else None,
        "saved_before": put.saved_before,
        "version_skipped": put.skipped,
    }
