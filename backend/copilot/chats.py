#
# Chats and their turns.
#
#   run = send(chat_id, "Look at call 099")     # starts a turn on the server; closing the tab doesn't stop it
#   stop(chat_id)
#   detail(chat_id)                             # what a reload needs: items (the live ones too) and the stream position
#
# A turn turns the runtime's events into items (stored) and stream events (live). Text being written
# lives in memory and is stored when it is complete.
#
# Everything here runs on the event loop, never in a worker thread: a snapshot and the events around
# it have to agree.
#

from __future__ import annotations

import asyncio
import functools
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from loguru import logger
from sqlmodel import Session, func, select

from app import costs, rule_checks, store, tasks
from app.db import iso, session_scope, utcnow
from app.models import Chat, ChatItem, ChatRun, GuidelineChat, Proposal, new_id
from app.settings import SUBAGENT_MODEL

from . import context, findings, gate, proposals, stream
from .pydantic_runtime import PydanticRuntime
from .runtime import Ended, Runtime, TextDelta, TextEnded, TextStarted, ToolEnded, ToolStarted, Turn, Usage, UsageSoFar
from .tools import Toolbox, title

MODELS = json.loads((Path(__file__).parent / "models.json").read_text())
MAX_OUTPUT = 20_000  # characters of a tool's output kept for the debug toggle

NO_ANSWER = "The model didn't answer. Send your message again to go on."

_runtime: Runtime = PydanticRuntime()


class RunActive(Exception):
    """The chat is still answering."""


class UnknownModel(ValueError):
    pass


def refuse_while_running(chat_id: Optional[str]) -> None:
    if chat_id in _live:
        raise RunActive("The copilot is still working in this chat. Stop it first, or wait.")


@dataclass
class _Live:
    """A turn in progress."""

    chat_id: str
    agent_id: str
    run_id: str
    turn: Turn
    toolbox: Toolbox
    task: Optional[asyncio.Task] = None
    items: dict[str, dict] = field(default_factory=dict)  # not stored yet: the event's id -> item
    early: dict[str, dict] = field(default_factory=dict)  # progress of a tool whose ToolStarted is still to come
    tool_calls: int = 0
    usage: Usage = field(default_factory=Usage)


_live: dict[str, _Live] = {}  # chat id -> its turn


# ---- chats ------------------------------------------------------------------------------------


def check_model(model: str) -> str:
    if model not in {m["id"] for m in MODELS["models"]}:
        raise UnknownModel(f"'{model}' is not one of the copilot's models.")
    return model


def create(agent_id: str, *, title: str = "", model: Optional[str] = None) -> dict:
    with session_scope() as s:
        store.get_agent(s, agent_id)
        chat = Chat(agent_id=agent_id, title=title, model=check_model(model or MODELS["default"]))
        s.add(chat)
        s.flush()
        out = chat_dict(s, chat)
    stream.publish(agent_id, "chat.updated", chat_id=chat.id, chat=out)
    return out


def get(session: Session, chat_id: str) -> Chat:
    chat = session.get(Chat, chat_id)
    if chat is None:
        raise store.NotFound(f"chat {chat_id} not found")
    return chat


def list_for(session: Session, agent_id: str) -> list[dict]:
    store.get_agent(session, agent_id)
    rows = session.exec(select(Chat).where(Chat.agent_id == agent_id).order_by(Chat.updated_at.desc())).all()
    return [chat_dict(session, c) for c in rows]


def update(chat_id: str, **changes: Any) -> dict:
    """title, pinned, model."""
    if changes.get("model") is not None:
        check_model(changes["model"])
    with session_scope() as s:
        chat = get(s, chat_id)
        for key, value in changes.items():
            if value is not None:
                setattr(chat, key, value)
        s.add(chat)
    return _announce(chat_id)


async def delete(chat_id: str) -> None:
    """Its proposals stay: they belong to the agent."""
    await _end(chat_id)
    with session_scope() as s:
        chat = get(s, chat_id)
        agent_id = chat.agent_id
        for table in (ChatItem, ChatRun, GuidelineChat):
            for row in s.exec(select(table).where(table.chat_id == chat_id)).all():
                s.delete(row)
        s.flush()
        s.delete(chat)
    stream.publish(agent_id, "chat.deleted", chat_id=chat_id)


def _announce(chat_id: str) -> dict:
    with session_scope() as s:
        out = chat_dict(s, get(s, chat_id))
    stream.publish(out["agent_id"], "chat.updated", chat_id=chat_id, chat=out)
    return out


# ---- a turn -------------------------------------------------------------------------------------


def send(
    chat_id: str,
    text: str,
    *,
    proposal_id: Optional[str] = None,
    note_ids: Optional[list[str]] = None,
    brief: str = "",
) -> dict:
    """Start a turn. Returns {run_id, item_id}. Raises RunActive while the last one runs.

    With `proposal_id` the message is about that proposal ("redo it on my draft", "try again"): the turn is told
    what it was, how it did and what the user changed since, and what it proposes takes its place. `note_ids` are
    raw notes that go with the message, `brief` is what the app itself tells the turn about it."""
    refuse_while_running(chat_id)
    with session_scope() as s:
        chat = get(s, chat_id)
        frozen = proposals.Frozen.now(s, chat.agent_id)
        about = _about(s, chat, proposal_id) if proposal_id else None
        notes = [store.get_note(s, i) for i in note_ids or []]
        if any(n.agent_id != chat.agent_id for n in notes):
            raise store.NotFound("a note of another agent")
        chips = [store.note_dict(n, with_text=False) for n in notes]
        extra = [context.about_proposal(s, about, frozen)] if about else []
        extra += [context.attached(notes)] if notes else []
        extra += [brief] if brief else []
        if not chat.title:
            chat.title = _title(text)
        chat.updated_at = utcnow()
        s.add(chat)
        run = ChatRun(chat_id=chat_id)
        s.add(run)
        s.flush()
        toolbox = Toolbox(
            chat.agent_id, chat_id, frozen=frozen, about=proposal_id, ask=_asker(chat.model), runtime=_runtime
        )
        turn = Turn(
            prompt=text,
            instructions=context.instructions(s, chat.agent_id, chat_id),
            model=chat.model,
            tools=toolbox.tools(),
            history=list(chat.history),
            context="\n\n".join(extra),
        )
        live = _Live(chat_id=chat_id, agent_id=chat.agent_id, run_id=run.id, turn=turn, toolbox=toolbox)
        turn.on_progress = functools.partial(_on_progress, live)
        started = run_dict(run)
    _live[chat_id] = live
    item = _store(live, _item(live, "user", text=text, proposal_id=proposal_id, notes=chips), started=True)
    stream.publish(live.agent_id, "run.started", chat_id=chat_id, run=started)
    gate.announce_finding(chat_id)
    _announce(chat_id)
    live.task = tasks.spawn(_run(live), name=f"copilot-{chat_id}", kind="copilot")
    return {"run_id": live.run_id, "item_id": item["id"]}


def investigate(finding_id: str, *, model: Optional[str] = None) -> dict:
    """Have the copilot look into a finding, in its own chat. Returns {chat, run_id, item_id}."""
    with session_scope() as s:
        row = findings.get(s, finding_id)
        chat_id, agent_id, title, told = row.chat_id, row.agent_id, row.title, findings.in_words(s, row)
        if chat_id is not None and s.get(Chat, chat_id) is None:  # it was deleted
            chat_id = None
    if chat_id is None:
        chat_id = create(agent_id, title=title, model=model)["id"]
        with session_scope() as s:
            findings.investigated_in(s, finding_id, chat_id)
    sent = send(chat_id, f"Look into this: {title}", brief=f"{told}\n{context.INVESTIGATE}")
    with session_scope() as s:
        return {"chat": chat_dict(s, get(s, chat_id)), **sent}


def check_guideline(agent_id: str, guideline_id: str, *, model: Optional[str] = None) -> dict:
    """Have the copilot read calls and say whether they keep a guideline line of the draft, in a chat of its own. Asked
    again, it goes on in the same chat. Returns {chat, run_id, item_id}."""
    with session_scope() as s:
        line = next((x for x in rule_checks.guideline_lines(s, agent_id) if x["id"] == guideline_id), None)
        if line is None:
            raise store.NotFound(f"guideline {guideline_id} not found in the draft")
        known = s.get(GuidelineChat, (agent_id, guideline_id))
        chat_id = known.chat_id if known else None
    if chat_id is None:
        chat_id = create(agent_id, title=line["text"], model=model)["id"]
        with session_scope() as s:
            s.add(GuidelineChat(agent_id=agent_id, guideline_id=guideline_id, chat_id=chat_id))
    sent = send(chat_id, f"Check this guideline: {line['text']}", brief=context.about_guideline(line))
    with session_scope() as s:
        return {"chat": chat_dict(s, get(s, chat_id)), **sent}


def of_guidelines(session: Session, agent_id: str) -> dict[str, str]:
    """{guideline id: the chat it was checked in}"""
    rows = session.exec(select(GuidelineChat).where(GuidelineChat.agent_id == agent_id)).all()
    return {r.guideline_id: r.chat_id for r in rows}


def _asker(model: str):
    async def ask(instructions: str, prompt: str, shape: type) -> tuple[Any, Usage]:
        return await _runtime.answer(model, instructions, prompt, shape)

    return ask


def _about(session: Session, chat: Chat, proposal_id: str) -> Proposal:
    row = proposals.get(session, proposal_id)
    if row.agent_id != chat.agent_id:
        raise store.NotFound(f"proposal {proposal_id} not found")
    if row.state not in proposals.OPEN:
        raise proposals.ProposalError("not_ready", f"That change is already {row.state}.")
    return row


def stop(chat_id: str) -> bool:
    """Ask the turn to end. It settles within moments, with a notice in the chat."""
    live = _live.get(chat_id)
    if live is None:
        return False
    live.turn.stop.set()
    return True


async def _end(chat_id: str) -> None:
    """Stop the turn and wait until it is recorded."""
    live = _live.get(chat_id)
    if live is not None and live.task is not None:
        live.turn.stop.set()
        await asyncio.wait([live.task], timeout=10)


async def close_all(agent_id: Optional[str] = None) -> None:
    """End every turn (server shutdown), or those of one agent (it is being deleted)."""
    chats = [c for c, live in _live.items() if agent_id in (None, live.agent_id)]
    await asyncio.gather(*(_end(c) for c in chats))


async def _run(live: _Live) -> None:
    ended = Ended("error", live.turn.history, Usage(), "the turn ended without a word")
    try:
        async for event in _runtime.run(live.turn):
            if isinstance(event, Ended):
                ended = event
                continue
            try:
                _on_event(live, event)
            except Exception:  # showing a turn must never cost the turn
                logger.exception(f"[copilot {live.chat_id}] could not show {type(event).__name__}")
    except Exception as e:  # the runtime promises not to; a turn must never hang on "running"
        logger.exception(f"[copilot {live.chat_id}] the runtime broke")
        ended.error = f"{type(e).__name__}: {e}"
    finally:
        _settle(live, ended)


def _on_event(live: _Live, event: Any) -> None:
    if isinstance(event, TextStarted):
        item = _item(live, "text", text="", status="streaming")
        live.items[event.id] = item
        stream.publish(live.agent_id, "item.started", chat_id=live.chat_id, item=dict(item))
    elif isinstance(event, TextDelta):
        item = live.items.get(event.id)
        if item is None:
            return
        item["text"] += event.text
        stream.publish(live.agent_id, "item.delta", chat_id=live.chat_id, item_id=item["id"], text=event.text)
    elif isinstance(event, TextEnded) and event.id in live.items:
        _store(live, {**live.items.pop(event.id), "status": "done"})
    elif isinstance(event, UsageSoFar):
        live.usage = event.usage
        _announce(live.chat_id)
    elif isinstance(event, ToolStarted):
        live.tool_calls += 1
        item = _item(
            live,
            "tool",
            tool=event.tool,
            title=title(event.tool, event.input),
            status="running",
            summary=None,
            refs=_refs({}),
            input=event.input,
            output=None,
        )
        item.update(live.early.pop(event.id, {}))
        live.items[event.id] = item
        stream.publish(live.agent_id, "item.started", chat_id=live.chat_id, item=dict(item))
    elif isinstance(event, ToolEnded) and event.id in live.items:
        item = live.items[event.id]
        item.update(refs=_refs(event.result.refs), output=event.result.text[:MAX_OUTPUT])
        if "subagents" not in item:  # they say themselves how it went
            item.update(status="ok" if event.result.ok else "failed", summary=event.result.summary)
        _show(live, event.id)


def _on_progress(live: _Live, event_id: str, fields: dict) -> None:
    """A tool tells how far it is: its subagents, also after it has returned."""
    if event_id not in live.items:
        live.early[event_id] = fields
        return
    live.items[event_id].update(fields)
    _show(live, event_id)


def _show(live: _Live, event_id: str) -> None:
    """Send a tool's item as it is now, and store it once the tool has returned and nothing of it goes on."""
    item = live.items[event_id]
    if item["status"] == "running" or item["output"] is None:
        stream.publish(live.agent_id, "item.updated", chat_id=live.chat_id, item=dict(item))
    else:
        _store(live, live.items.pop(event_id))


TOKENS = ("input_tokens", "cached_tokens", "output_tokens", "written_tokens")


def _usage_dict(live: _Live) -> dict:
    own = _add([live.usage, *live.toolbox.asked])
    others = _add(live.toolbox.spent_by_subagents)
    return {
        **{k: own[k] + others[k] for k in TOKENS[:3]},
        "cost_usd": costs.add(costs.cost_usd(live.turn.model, **own), costs.cost_usd(SUBAGENT_MODEL, **others)),
        "simulation_cost_usd": live.toolbox.simulation_cost(),
    }


def _add(usages: list[Usage]) -> dict[str, int]:
    return {k: sum(getattr(u, k) for u in usages) for k in TOKENS}


def _settle(live: _Live, ended: Ended) -> None:
    """Store what was cut short, say why it ended, and close the run."""
    for item in list(live.items.values()):
        if item["type"] == "text":
            _store(live, {**item, "status": "done"}) if item["text"] else None
        elif item["status"] == "running":
            rows = item.get("subagents", [])
            for row in (r for r in rows if r["status"] in ("waiting", "running")):
                row["status"] = "stopped"
            _store(live, {**item, "status": "failed", "summary": "Not finished"})
        else:  # its subagents were stopped, and say so
            _store(live, item)
    live.items.clear()
    if ended.status != "done":
        text = _notice(live, ended)
        _store(live, _item(live, "notice", code=ended.status, text=text), started=True)
    if ended.usage.input_tokens:  # else it broke, and what is known so far has to do
        live.usage = ended.usage
    with session_scope() as s:
        chat = s.get(Chat, live.chat_id)
        run = s.get(ChatRun, live.run_id)
        if chat is not None and run is not None:  # deleted while it ran
            chat.history = ended.history
            chat.updated_at = utcnow()
            run.status, run.ended_at, run.tool_calls = ended.status, utcnow(), live.tool_calls
            run.error = {"message": ended.error, "retryable": True} if ended.status == "error" else None
            run.usage = _usage_dict(live)
            s.add(chat)
            s.add(run)
        out = run_dict(run) if run is not None else None
    _live.pop(live.chat_id, None)
    if out is not None:
        stream.publish(live.agent_id, "run.ended", chat_id=live.chat_id, run=out)
        _announce(live.chat_id)
        gate.announce_finding(live.chat_id)


def _notice(live: _Live, ended: Ended) -> str:
    """Why a turn ended early, in plain words. What the model's service said is in the run's `error`."""
    if ended.status == "stopped":
        return "Stopped."
    if ended.status == "error":
        return NO_ANSWER
    minutes = round(live.turn.max_seconds / 60)
    used = f"{live.turn.max_tool_calls} tool calls" if ended.used_up == "tools" else f"{minutes} minutes"
    return f"Stopped: {used} used up. Send a message to go on."


def mark_interrupted(session: Session) -> None:
    """The server restarted: turns that were running are over."""
    for run in session.exec(select(ChatRun).where(ChatRun.status == "running")).all():
        run.status, run.ended_at = "error", utcnow()
        run.error = {"message": "The server restarted.", "retryable": True}
        session.add(run)
        order = session.exec(select(func.max(ChatItem.order)).where(ChatItem.chat_id == run.chat_id)).one() or 0
        data = {"code": "interrupted", "text": "The server restarted, so this stopped. Send a message to continue."}
        session.add(ChatItem(chat_id=run.chat_id, run_id=run.id, order=order + 1, type="notice", data=data))


# ---- items ----------------------------------------------------------------------------------------


def _item(live: _Live, type_: str, **data: Any) -> dict:
    with session_scope() as s:
        stored = s.exec(select(func.max(ChatItem.order)).where(ChatItem.chat_id == live.chat_id)).one() or 0
    order = max([stored, *(i["order"] for i in live.items.values())]) + 1
    return {
        "id": new_id(),
        "chat_id": live.chat_id,
        "run_id": live.run_id,
        "order": order,
        "type": type_,
        "at": iso(utcnow()),
        **data,
    }


_COLUMNS = ("id", "chat_id", "run_id", "order", "type", "at")


def _store(live: _Live, item: dict, *, started: bool = False) -> dict:
    """An item in its final form: into the database and out to the stream."""
    with session_scope() as s:
        if s.get(Chat, live.chat_id) is None:
            return item
        s.add(
            ChatItem(
                **{k: item[k] for k in _COLUMNS if k != "at"},
                at=datetime.fromisoformat(item["at"]),
                data={k: v for k, v in item.items() if k not in _COLUMNS},
            )
        )
    if started:
        stream.publish(live.agent_id, "item.started", chat_id=live.chat_id, item=item)
    stream.publish(live.agent_id, "item.completed", chat_id=live.chat_id, item=item)
    return item


def _refs(refs: dict) -> dict:
    empty = {"call_ids": [], "step_ids": [], "transition_ids": [], "rule_ids": [], "seed_ids": [], "proposal_id": None}
    return {**empty, **refs}


# ---- reading --------------------------------------------------------------------------------------


def detail(chat_id: str) -> dict:
    with session_scope() as s:
        chat = get(s, chat_id)
        rows = s.exec(select(ChatItem).where(ChatItem.chat_id == chat_id)).all()
        items = [{**{k: getattr(r, k) for k in _COLUMNS}, "at": iso(r.at), **r.data} for r in rows]
        live = _live.get(chat_id)
        items += [dict(i) for i in live.items.values()] if live else []
        return {
            "chat": chat_dict(s, chat),
            "items": sorted(items, key=lambda i: i["order"]),
            "proposals": [proposals.as_dict(s, p) for p in proposals.list_for(s, chat.agent_id, chat_id=chat_id)],
            "stream": stream.position(chat.agent_id),
        }


def chat_dict(session: Session, chat: Chat) -> dict:
    runs = session.exec(select(ChatRun).where(ChatRun.chat_id == chat.id).order_by(ChatRun.started_at)).all()
    gates = session.exec(select(Proposal.gate).where(Proposal.chat_id == chat.id)).all()
    live = _live.get(chat.id)
    used = [r.usage for r in runs if r.usage] + ([_usage_dict(live)] if live else [])
    return {
        "id": chat.id,
        "agent_id": chat.agent_id,
        "title": chat.title,
        "pinned": chat.pinned,
        "model": chat.model,
        "created_at": iso(chat.created_at),
        "updated_at": iso(chat.updated_at),
        "run": run_dict(runs[-1]) if runs else None,
        "usage": {
            **{k: sum(u[k] for u in used) for k in ("input_tokens", "cached_tokens", "output_tokens")},
            "cost_usd": costs.add(*(u["cost_usd"] for u in used)),
            "simulation_cost_usd": costs.add(
                *(u["simulation_cost_usd"] for u in used), *(g.get("cost_usd", 0.0) for g in gates if g)
            ),
        },
    }


def run_dict(run: ChatRun) -> dict:
    live = _live.get(run.chat_id)
    return {
        "id": run.id,
        "status": run.status,
        "started_at": iso(run.started_at),
        "ended_at": iso(run.ended_at),
        "tool_calls": live.tool_calls if live and live.run_id == run.id else run.tool_calls,
        "error": run.error,
    }


def _title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= 60 else line[:57].rsplit(" ", 1)[0] + "..."
