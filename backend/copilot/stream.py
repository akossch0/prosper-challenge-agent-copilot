#
# The event stream of the open agent.
#
#   publish(agent_id, "item.delta", chat_id=..., item_id=..., text=...)    # from any thread
#   position(agent_id)                                                     # {"id", "seq"} for a snapshot
#   async for event in subscribe(agent_id, stream_id, after): ...          # missed events, then live ones
#
# Events live in memory: everything they describe is stored elsewhere, so a reader that is too far
# behind, or connects to a restarted server, gets `reset` and loads the snapshot again.
#

from __future__ import annotations

import asyncio
import secrets
import threading
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Optional

from app.db import iso, utcnow

KEEP = 5000  # events per agent, a few long copilot turns

STREAM_ID = f"s_{secrets.token_hex(4)}"  # one per server process


@dataclass
class _Channel:
    seq: int = 0
    recent: deque[dict] = field(default_factory=lambda: deque(maxlen=KEEP))
    readers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = field(default_factory=list)


_channels: dict[str, _Channel] = {}
_lock = threading.Lock()  # sync routes publish from worker threads


def publish(agent_id: str, type_: str, *, chat_id: Optional[str] = None, **fields: Any) -> dict:
    with _lock:
        channel = _channels.setdefault(agent_id, _Channel())
        channel.seq += 1
        event = {
            "seq": channel.seq,
            "type": type_,
            "at": iso(utcnow()),
            "agent_id": agent_id,
            "chat_id": chat_id,
            **fields,
        }
        channel.recent.append(event)
        for loop, queue in list(channel.readers):
            if loop.is_closed():
                channel.readers.remove((loop, queue))
            else:
                loop.call_soon_threadsafe(queue.put_nowait, event)
        return event


def position(agent_id: str) -> dict:
    with _lock:
        channel = _channels.get(agent_id)
        return {"id": STREAM_ID, "seq": channel.seq if channel else 0}


async def subscribe(agent_id: str, stream_id: Optional[str] = None, after: Optional[int] = None) -> AsyncIterator[dict]:
    """Every event after `after`, then live ones, forever. Without a position it starts now."""
    queue: asyncio.Queue = asyncio.Queue()
    reader = (asyncio.get_running_loop(), queue)
    with _lock:
        channel = _channels.setdefault(agent_id, _Channel())
        oldest = channel.recent[0]["seq"] if channel.recent else channel.seq + 1
        lost = after is not None and (stream_id != STREAM_ID or after > channel.seq or after + 1 < oldest)
        missed = [e for e in channel.recent if e["seq"] > after] if after is not None and not lost else []
        seq = channel.seq
        channel.readers.append(reader)
    try:
        if lost:
            yield {"seq": seq, "type": "reset", "at": iso(utcnow()), "agent_id": agent_id, "chat_id": None}
        for event in missed:
            yield event
        while True:
            yield await queue.get()
    finally:
        with _lock:
            if reader in channel.readers:
                channel.readers.remove(reader)


def forget(agent_id: str) -> None:
    """The agent was deleted."""
    with _lock:
        _channels.pop(agent_id, None)
