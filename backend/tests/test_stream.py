"""The event stream: nothing lost between a snapshot and going live, and `reset` when it can't be helped."""

import asyncio
import threading

import pytest

from copilot import stream


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(stream, "_channels", {})


async def take(events, n):
    return [await asyncio.wait_for(anext(events), 2) for _ in range(n)]


async def test_missed_events_then_live_ones_in_order():
    for i in range(5):
        stream.publish("a", "item.delta", chat_id="c", text=str(i))
    stream.publish("other", "item.delta", text="not ours")
    at = stream.position("a")
    assert at == {"id": stream.STREAM_ID, "seq": 5}
    events = stream.subscribe("a", at["id"], 3)
    assert [e["seq"] for e in await take(events, 2)] == [4, 5]
    threading.Thread(target=lambda: [stream.publish("a", "item.delta", text="live") for _ in range(50)]).start()
    assert [e["seq"] for e in await take(events, 50)] == list(range(6, 56))
    await events.aclose()
    assert stream._channels["a"].readers == []


@pytest.mark.parametrize("position", [("s_old", 3), (stream.STREAM_ID, 1), (stream.STREAM_ID, 999)])
async def test_a_reader_that_cannot_catch_up_is_told_to_reload(monkeypatch, position):
    monkeypatch.setattr(stream, "KEEP", 3)
    for _ in range(6):
        stream.publish("a", "item.delta")
    stream._channels["a"].recent = type(stream._channels["a"].recent)(stream._channels["a"].recent, maxlen=3)
    events = stream.subscribe("a", *position)
    first = (await take(events, 1))[0]
    assert first["type"] == "reset" and first["seq"] == 6
    stream.publish("a", "chat.updated")
    assert (await take(events, 1))[0]["seq"] == 7


async def test_without_a_position_it_starts_now():
    stream.publish("a", "chat.updated")
    events = stream.subscribe("a")
    waiting = asyncio.ensure_future(anext(events))
    await asyncio.sleep(0)
    stream.publish("a", "chat.updated")
    assert (await waiting)["seq"] == 2
