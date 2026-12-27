"""Chats over HTTP and the stream, with a scripted runtime: what is stored, what is sent, and that a
snapshot plus the events after it always add up to the whole chat."""

import asyncio
import json

import httpx
import pytest

from app import store
from app.api.copilot import sse
from app.db import session_scope
from app.models import ChatItem, ChatRun
from app.server import create_app
from copilot import chats, stream, tools
from copilot.runtime import Ended, TextDelta, TextEnded, TextStarted, ToolEnded, ToolResult, ToolStarted, Usage

CLINIC = "clinic_scheduler"


class Script:
    """A runtime that plays events. asyncio.Event entries wait; `stop` is honoured while waiting."""

    def __init__(self):
        self.turns, self.play = [], []

    async def run(self, turn):
        self.turns.append(turn)
        for e in self.play:
            if isinstance(e, asyncio.Event):
                waits = [asyncio.ensure_future(e.wait()), asyncio.ensure_future(turn.stop.wait())]
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
                [w.cancel() for w in waits]
                if turn.stop.is_set():
                    yield Ended("stopped", ["cut"], Usage(10, 0, 1, 1))
                    return
            elif isinstance(e, Exception):
                raise e
            else:
                yield e
        yield Ended("done", ["kept"], Usage(1000, 500, 100, 1))


READ = [
    ToolStarted("c1", "read_call", {"call_id": "clinic_scheduler-099"}),
    ToolEnded("c1", ToolResult("the call", "18 lines", {"call_ids": ["clinic_scheduler-099"]})),
]


def text(id_, *parts):
    return [TextStarted(id_), *(TextDelta(id_, p) for p in parts), TextEnded(id_)]


@pytest.fixture
async def api(tmp_db, monkeypatch):
    script = Script()
    monkeypatch.setattr(chats, "_runtime", script)
    monkeypatch.setattr(chats, "_live", {})
    monkeypatch.setattr(stream, "_channels", {})
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.script = script
            yield client


async def new_chat(api, **body) -> str:
    r = await api.post(f"/api/agents/{CLINIC}/chats", json=body)
    assert r.status_code == 201
    return r.json()["id"]


async def finished(chat_id):
    live = chats._live.get(chat_id)
    if live:
        await asyncio.wait_for(asyncio.wait([live.task]), 3)


async def until(condition):
    for _ in range(300):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("never happened")


async def test_a_turn_is_stored_and_streamed(api):
    api.script.play = [*READ, *text("t1", "The old one ", "stayed booked.")]
    chat_id = await new_chat(api)
    r = await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Look at call 099"})
    assert r.status_code == 202
    await finished(chat_id)
    d = (await api.get(f"/api/chats/{chat_id}")).json()
    assert [(i["type"], i["order"]) for i in d["items"]] == [("user", 1), ("tool", 2), ("text", 3)]
    assert d["items"][0]["id"] == r.json()["item_id"]
    tool = d["items"][1]
    assert (tool["title"], tool["status"], tool["summary"]) == ("Read call 099", "ok", "18 lines")
    assert tool["refs"]["call_ids"] == ["clinic_scheduler-099"] and tool["refs"]["proposal_id"] is None
    assert tool["output"] == "the call" and tool["input"] == {"call_id": "clinic_scheduler-099"}
    assert d["items"][2]["text"] == "The old one stayed booked." and d["items"][2]["status"] == "done"
    assert d["chat"]["title"] == "Look at call 099" and d["chat"]["run"]["status"] == "done"
    assert d["chat"]["run"]["id"] == r.json()["run_id"] and d["chat"]["run"]["tool_calls"] == 1
    assert d["chat"]["usage"]["input_tokens"] == 1000 and d["chat"]["usage"]["cost_usd"] > 0

    types = [e["type"] for e in stream._channels[CLINIC].recent]
    assert types[0] == "chat.updated" and types[-2:] == ["run.ended", "chat.updated"]
    assert types.count("item.delta") == 2 and types.count("item.completed") == 3
    # The next turn goes on from the stored history, with a summary made for it.
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "And 138?"})
    await finished(chat_id)
    assert api.script.turns[1].history == ["kept"] and "## Steps" in api.script.turns[1].instructions
    assert (await api.get(f"/api/chats/{chat_id}")).json()["chat"]["usage"]["input_tokens"] == 2000


async def test_a_reload_in_the_middle_loses_nothing(api):
    """A snapshot taken at any moment, plus the events after its seq, gives the same chat as watching it all."""
    gates = [asyncio.Event() for _ in range(3)]
    started, delta1, delta2, ended = text("t1", "One ", "two.")
    api.script.play = [READ[0], gates[0], READ[1], started, delta1, gates[1], delta2, ended, gates[2]]
    chat_id = await new_chat(api)
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Go"})
    snapshots = []
    for i, gate in enumerate(gates):
        await until(lambda n=i: len(stream._channels[CLINIC].recent) >= [6, 9, 11][n])
        snapshots.append((await api.get(f"/api/chats/{chat_id}")).json())
        gate.set()
    await finished(chat_id)
    final = (await api.get(f"/api/chats/{chat_id}")).json()["items"]
    assert [i["status"] for i in snapshots[0]["items"][1:]] == ["running"]
    assert snapshots[1]["items"][-1]["text"] == "One " and snapshots[1]["items"][-1]["status"] == "streaming"
    for shot in snapshots:
        items = {i["id"]: i for i in shot["items"]}
        for e in stream._channels[CLINIC].recent:
            if e["seq"] <= shot["stream"]["seq"]:
                continue
            if e["type"] in ("item.started", "item.completed"):
                items[e["item"]["id"]] = dict(e["item"])
            elif e["type"] == "item.delta":
                items[e["item_id"]]["text"] += e["text"]
        assert sorted(items.values(), key=lambda i: i["order"]) == final


async def test_stop_and_one_turn_at_a_time(api):
    api.script.play = [READ[0], asyncio.Event()]
    chat_id, other = await new_chat(api), await new_chat(api)
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Go"})
    r = await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Again"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "run_active"
    assert (
        await api.post(f"/api/chats/{other}/messages", json={"text": "Go"})
    ).status_code == 202  # chats are independent
    assert (await api.post(f"/api/chats/{chat_id}/stop")).json() == {"stopped": True}
    await finished(chat_id)
    d = (await api.get(f"/api/chats/{chat_id}")).json()
    assert d["chat"]["run"]["status"] == "stopped" and chats._live.keys() == {other}
    assert d["items"][1]["status"] == "failed" and d["items"][1]["summary"] == "Not finished"
    assert d["items"][2] == {**d["items"][2], "type": "notice", "code": "stopped", "text": "Stopped."}
    assert (await api.post(f"/api/chats/{chat_id}/stop")).json() == {"stopped": False}


@pytest.mark.parametrize("ending", ["limit", "error", "crash"])
async def test_however_it_ends_the_chat_says_so_and_goes_on(api, monkeypatch, ending):
    async def run(turn):
        yield TextStarted("t1")
        yield TextDelta("t1", "Half a sen")
        if ending == "crash":
            raise RuntimeError("bug")
        yield Ended(ending, ["cut"], Usage(), "APIError: 500" if ending == "error" else None)

    monkeypatch.setattr(api.script, "run", run)
    chat_id = await new_chat(api)
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Go"})
    await finished(chat_id)
    d = (await api.get(f"/api/chats/{chat_id}")).json()
    assert d["items"][1]["text"] == "Half a sen" and d["items"][1]["status"] == "done"
    code = "limit" if ending == "limit" else "error"
    assert d["items"][2]["code"] == d["chat"]["run"]["status"] == code
    assert (d["chat"]["run"]["error"] is None) == (ending == "limit")
    assert chats._live == {}


async def test_a_restart_during_a_turn_is_told(api):
    chat_id = await new_chat(api)
    with session_scope() as s:
        s.add(ChatRun(chat_id=chat_id))
        s.add(ChatItem(chat_id=chat_id, order=1, type="user", data={"text": "Go"}))
    with session_scope() as s:
        chats.mark_interrupted(s)
    d = (await api.get(f"/api/chats/{chat_id}")).json()
    assert d["chat"]["run"]["status"] == "error" and d["items"][-1]["code"] == "interrupted"


async def test_chats_can_be_renamed_pinned_and_deleted(api):
    chat_id = await new_chat(api, title="First", model="openai:gpt-6.1-terra")
    r = await api.patch(f"/api/chats/{chat_id}", json={"title": "Moves", "pinned": True})
    assert (r.json()["title"], r.json()["pinned"], r.json()["model"]) == ("Moves", True, "openai:gpt-6.1-terra")
    for bad in (
        await api.post(f"/api/agents/{CLINIC}/chats", json={"model": "openai:nope"}),
        await api.patch(f"/api/chats/{chat_id}", json={"model": "openai:nope"}),
    ):
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "unknown_model"
    assert (await api.post(f"/api/chats/{chat_id}/messages", json={"text": "  "})).status_code == 422
    api.script.play = [READ[0], asyncio.Event()]
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Go"})
    assert (await api.delete(f"/api/chats/{chat_id}")).status_code == 204
    assert (await api.get(f"/api/chats/{chat_id}")).status_code == 404 and chats._live == {}
    assert (await api.get(f"/api/agents/{CLINIC}/chats")).json() == []


async def test_deleting_the_agent_ends_its_turns(api):
    api.script.play = [READ[0], asyncio.Event()]
    chat_id = await new_chat(api)
    await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Go"})
    assert (await api.delete(f"/api/agents/{CLINIC}")).status_code == 204
    assert chats._live == {} and (await api.get(f"/api/chats/{chat_id}")).status_code == 404


async def test_checking_a_guideline_has_a_chat_of_its_own(api):
    api.script.play = text("t", "Kept in the 6 calls I read.")
    base = f"/api/agents/{CLINIC}/guidelines"

    async def line(id_):
        return next(x for x in (await api.get(base)).json()["lines"] if x["id"] == id_)

    unchecked = next(x for x in (await api.get(base)).json()["lines"] if not x["checks"])
    r = await api.post(f"{base}/{unchecked['id']}/check", json={})
    chat = r.json()["chat"]
    assert r.status_code == 202 and chat["title"] == unchecked["text"]
    await finished(chat["id"])
    told = api.script.turns[0].context
    assert unchecked["text"] in told and "No code checks it." in told and "Load `check-guideline`" in told
    assert (await line(unchecked["id"]))["chat_id"] == chat["id"] and (await line("gl_booked"))["chat_id"] is None

    # Asked again, it goes on there. What code found is told, so it isn't looked for twice.
    assert (await api.post(f"{base}/{unchecked['id']}/check")).json()["chat"]["id"] == chat["id"]
    await finished(chat["id"])
    other = (await api.post(f"{base}/gl_booked/check")).json()["chat"]["id"]
    await finished(other)
    assert other != chat["id"] and "Code checks: The appointment is booked before" in api.script.turns[2].context

    assert (await api.post(f"{base}/gl_nope/check")).status_code == 404
    assert (await api.delete(f"/api/chats/{chat['id']}")).status_code == 204
    assert (await line(unchecked["id"]))["chat_id"] is None
    assert (await api.delete(f"/api/agents/{CLINIC}")).status_code == 204


async def test_the_snapshot_and_the_models(api):
    snap = (await api.get(f"/api/agents/{CLINIC}/copilot")).json()
    assert snap == {"stream": {"id": stream.STREAM_ID, "seq": 0}, "chats": [], "proposals": [], "draft_revision": 1}
    m = (await api.get("/api/copilot/models")).json()
    assert m["default"] == "openai:gpt-6.2-sol" and m["default"] in [x["id"] for x in m["models"]]
    assert (await api.get("/api/agents/nope/copilot")).status_code == 404
    assert (await api.get("/api/agents/nope/copilot/stream")).status_code == 404


async def test_draft_changes_reach_the_stream(api):
    doc = (await api.get(f"/api/agents/{CLINIC}")).json()["draft"]["config"]
    await api.put(f"/api/agents/{CLINIC}/draft", json={"config": doc, "base_revision": 1})
    await api.patch(f"/api/agents/{CLINIC}", json={"name": "New"})
    await api.post(f"/api/agents/{CLINIC}/versions/1/restore")
    got = [(e["type"], e["revision"], e["by"]) for e in stream._channels[CLINIC].recent]
    assert got == [("draft.changed", 2, "save"), ("draft.changed", 3, "rename"), ("draft.changed", 4, "restore")]


async def test_the_wire_format(monkeypatch):
    monkeypatch.setattr(stream, "_channels", {})
    monkeypatch.setattr("app.api.copilot.KEEP_ALIVE_S", 0.02)
    stream.publish("a", "item.delta", text="é\n")
    lines = sse("a", stream.STREAM_ID, 0)
    assert (await anext(lines)).startswith(":")
    message = await anext(lines)
    assert message.startswith(f"id: {stream.STREAM_ID}:1\ndata: ") and message.endswith("\n\n")
    assert json.loads(message.split("data: ", 1)[1])["text"] == "é\n" and message.count("\n") == 3
    assert await anext(lines) == ": still here\n\n"
    stream.publish("a", "item.delta", text="more")
    while (line := await anext(lines)).startswith(":"):
        pass
    assert "id: " in line
    await lines.aclose()
    assert stream._channels["a"].readers == []


async def test_a_reconnect_uses_the_last_event_id(api, monkeypatch):
    asked = []

    async def fake(agent_id, stream_id, after):
        asked.append((stream_id, after))
        yield ": ok\n\n"

    monkeypatch.setattr("app.api.copilot.sse", fake)
    url = f"/api/agents/{CLINIC}/copilot/stream?stream=s_1&after=4"
    await api.get(url)
    await api.get(url, headers={"Last-Event-ID": "s_2:9"})
    assert asked == [("s_1", 4), ("s_2", 9)]


def test_every_tool_has_a_title_whatever_the_model_sends():
    for name in (*tools.OFFERED, *tools.OLD):
        for args in ({}, {"raw": "x"}, {"rule": "x", "caller": "y"}, {"caller": {"name": "N"}, "rule": {"text": "T"}}):
            assert tools.title(name, args), name
    # The one object a tool takes may come without its name around it.
    assert tools.title("save_caller", {"name": "Moves", "caller": "James"}) == "Save the caller: Moves"
    assert tools.title("check_rule", {"type": "before", "text": "T"}) == "Check the rule: T"


async def test_the_copilot_cannot_apply_anything(tmp_db):
    """No tool applies, discards on request, or writes the draft."""
    assert not [n for n in (*tools.OFFERED, *tools.OLD) if "apply" in n or "discard" in n or "save_draft" in n]
    source = (chats.Path(tools.__file__)).read_text()
    for forbidden in ("proposals.apply", "save_draft", "create_version", "rebase(", "override"):
        assert forbidden not in source, forbidden
    assert store.save_draft is not None  # it exists; the tools just don't use it
