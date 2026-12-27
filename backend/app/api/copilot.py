# The copilot: its chats and the event stream.
#
# Every route here is async, so it runs on the event loop with the chats themselves and a snapshot
# never catches a turn halfway through an update.

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session

from copilot import chats, proposals, stream

from .. import store
from ..db import get_session, session_scope

router = APIRouter()

KEEP_ALIVE_S = 15.0


class ChatBody(BaseModel):
    title: Optional[str] = None
    model: Optional[str] = None


class ChatPatch(ChatBody):
    pinned: Optional[bool] = None


class MessageBody(BaseModel):
    text: str
    note_ids: list[str] = []  # raw notes that go with it (POST /agents/{id}/notes)
    proposal_id: Optional[str] = None  # the change this is about: "redo this on my draft", "try again"


@router.get("/copilot/models")
async def models() -> dict:
    return chats.MODELS


@router.get("/agents/{agent_id}/copilot")
async def snapshot(agent_id: str, session: Session = Depends(get_session)) -> dict:
    """Everything the side panel needs, and where in the stream it was taken."""
    return {
        "stream": stream.position(agent_id),
        "chats": chats.list_for(session, agent_id),
        "proposals": [proposals.as_dict(session, p) for p in proposals.list_for(session, agent_id)],
        "draft_revision": store.get_draft(session, agent_id).revision,
    }


@router.get("/agents/{agent_id}/copilot/stream")
async def events(
    agent_id: str,
    stream_id: Annotated[Optional[str], Query(alias="stream")] = None,
    after: Optional[int] = None,
    last_event_id: Optional[str] = Header(default=None),
) -> StreamingResponse:
    """`Last-Event-ID` (sent by a reconnecting EventSource) wins over the query."""
    with session_scope() as s:
        store.get_agent(s, agent_id)
    if last_event_id and last_event_id.rpartition(":")[2].isdigit():
        stream_id, _, seq = last_event_id.rpartition(":")
        after = int(seq)
    return StreamingResponse(
        sse(agent_id, stream_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def sse(agent_id: str, stream_id: Optional[str], after: Optional[int]) -> AsyncIterator[str]:
    source = stream.subscribe(agent_id, stream_id, after)
    upcoming = asyncio.ensure_future(anext(source))
    try:
        yield ": connected\n\n"  # the headers go out now, not with the first event
        while True:
            done, _ = await asyncio.wait([upcoming], timeout=KEEP_ALIVE_S)
            if not done:
                yield ": still here\n\n"
                continue
            event = upcoming.result()
            upcoming = asyncio.ensure_future(anext(source))
            yield f"id: {stream.STREAM_ID}:{event['seq']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
    finally:
        upcoming.cancel()
        await asyncio.gather(upcoming, return_exceptions=True)
        await source.aclose()


# ---- chats ----------------------------------------------------------------------------


@router.get("/agents/{agent_id}/chats")
async def list_chats(agent_id: str, session: Session = Depends(get_session)) -> list[dict]:
    return chats.list_for(session, agent_id)


@router.post("/agents/{agent_id}/chats", status_code=201)
async def create_chat(agent_id: str, body: Optional[ChatBody] = None) -> dict:
    body = body or ChatBody()
    return chats.create(agent_id, title=(body.title or "").strip(), model=body.model)


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: str) -> dict:
    return chats.detail(chat_id)


@router.patch("/chats/{chat_id}")
async def update_chat(chat_id: str, body: ChatPatch) -> dict:
    return chats.update(chat_id, **body.model_dump(exclude_none=True))


@router.delete("/chats/{chat_id}", status_code=204)
async def delete_chat(chat_id: str) -> Response:
    await chats.delete(chat_id)
    return Response(status_code=204)


@router.post("/chats/{chat_id}/messages", status_code=202)
async def send_message(chat_id: str, body: MessageBody) -> dict:
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="text must not be empty")
    return chats.send(chat_id, text, proposal_id=body.proposal_id, note_ids=body.note_ids)


@router.post("/chats/{chat_id}/stop", status_code=202)
async def stop_chat(chat_id: str, session: Session = Depends(get_session)) -> dict:
    chats.get(session, chat_id)
    return {"stopped": chats.stop(chat_id)}
