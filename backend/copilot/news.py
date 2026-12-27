# What the start page says about each agent: one line of news, and the outline of its graph.
#
# News is the first of these that is true, worked out each time somebody looks:
#   working    the copilot is on it, or test calls are running
#   finding    the first finding on the Findings page that waits for somebody
#   change     a change that is ready to review and was made for something else
#   unfinished a change that waits for an answer, or was stopped
#   unchecked  production calls that nobody has checked against the guidelines yet

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func
from sqlmodel import Session, select

from app import store
from app.models import Call, Chat, ChatRun, FindingsRun, Proposal

from . import findings, proposals

UNTITLED = "Untitled agent"


def of_agent(session: Session, agent_id: str) -> dict[str, Any]:
    draft = store.config_at(session, agent_id, "draft")
    change = _newest(session, agent_id, "ready")
    unfinished = None if change else _newest(session, agent_id, "building")
    waiting = change or unfinished
    first = waiting is not None and not draft.get("nodes")  # nothing is applied yet: the change is the whole agent
    shown = waiting.config if first else draft
    name = shown.get("name") if first and draft.get("name") == UNTITLED else None
    return {
        "news": _working(session, agent_id)
        or _finding(session, agent_id)
        or _change("change", change, first)
        or _change("unfinished", unfinished, first)
        or _unchecked(session, agent_id),
        "outline": _outline(shown),
        "drafted_name": name if name != UNTITLED else None,
        "first_draft": first,
    }


def _working(session: Session, agent_id: str) -> Optional[dict]:
    chat_id = session.exec(
        select(Chat.id)
        .join(ChatRun, ChatRun.chat_id == Chat.id)
        .where(Chat.agent_id == agent_id, ChatRun.status == "running")
        .order_by(ChatRun.started_at.desc())
        .limit(1)
    ).first()
    if chat_id:
        return {"kind": "working", "chat_id": chat_id, "on": "copilot"}
    testing = session.exec(
        select(Proposal.chat_id).where(Proposal.agent_id == agent_id, Proposal.state == "checking").limit(1)
    ).first()
    return {"kind": "working", "chat_id": testing, "on": "tests"} if testing else None


def _finding(session: Session, agent_id: str) -> Optional[dict]:
    page = findings.page(session, agent_id)
    newest = page["newest_version"]

    def on_newest(f: dict) -> dict:
        return next((v for v in f["versions"] if v["number"] == newest), {"calls": 0, "of": None})

    review = [f for f in page["findings"] if f["group"] == "ready_to_review"]
    # One that only older versions have is not news.
    suggested = [
        f
        for f in page["findings"]
        if f["group"] == "suggested" and (f["came_back"] or newest is None or on_newest(f)["calls"])
    ]
    waiting = review + suggested
    if not waiting:
        return None
    f, at = waiting[0], on_newest(waiting[0])
    return {
        "kind": "finding",
        "id": f["id"],
        "title": f["title"],
        "group": f["group"],
        "came_back": f["came_back"],
        "chat_id": f["chat_id"],
        "calls": at["calls"] or f["count"],
        "of": at["of"],
        "more": len(waiting) - 1,
    }


def _newest(session: Session, agent_id: str, state: str) -> Optional[Proposal]:
    rows = session.exec(
        select(Proposal)
        .where(Proposal.agent_id == agent_id, Proposal.state == state, Proposal.chat_id.is_not(None))
        .order_by(Proposal.created_at.desc())
    ).all()
    # A check that was proposed along with a change to the graph shows on that change's card.
    return next((p for p in rows if proposals.changes_agent(p)), rows[0] if rows else None)


def _change(kind: str, change: Optional[Proposal], first: bool) -> Optional[dict]:
    return change and {"kind": kind, "chat_id": change.chat_id, "title": change.title, "first": first}


def _unchecked(session: Session, agent_id: str) -> Optional[dict]:
    if session.exec(select(FindingsRun.id).where(FindingsRun.agent_id == agent_id).limit(1)).first() is not None:
        return None
    calls = session.exec(
        select(func.count()).select_from(Call).where(Call.agent_id == agent_id, Call.source == "mock_production")
    ).one()
    return {"kind": "unchecked", "calls": calls} if calls else None


def _outline(config: dict) -> dict[str, Any]:
    """Which step leads to which, by number. The start is step 0."""
    nodes = config.get("nodes") or []
    start = config.get("initial_node")
    names = sorted((n["name"] for n in nodes), key=lambda name: name != start)
    at = {name: i for i, name in enumerate(names)}
    arrows = {(at[n["name"]], at[e["target"]]) for n in nodes for e in n.get("edges") or [] if e.get("target") in at}
    return {"steps": len(names), "arrows": [list(a) for a in sorted(arrows)]}
