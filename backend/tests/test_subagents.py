"""Subagents: what the copilot asks others to read, what the chat shows of it, and every way it can end. The real
runtime with scripted models, no network."""

import asyncio
import json
import re

import httpx
import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from app import costs
from app.db import get_engine, session_scope
from app.models import ChatItem
from app.server import create_app
from app.settings import SUBAGENT_MODEL
from copilot import chats, stream, subagents, tools
from copilot.pydantic_runtime import PydanticRuntime
from copilot.runtime import ToolResult, Turn, tool_run
from copilot.subagents import Answer, CountedAnswer, Job, Team, quoted
from tests.helpers import import_calls

CLINIC = "clinic_scheduler"


def job(i=1, **kw) -> Job:
    return Job(f"Caller {i}", "Did it go well?", "", "", **kw)


def team(n, answer, **kw) -> Team:
    fields = {"doing": f"Reading {n} calls", "done": f"Read {n} calls", **kw}
    return Team([job(i, call_id=f"c-{i}", number=i) for i in range(1, n + 1)], answer=answer, **fields)


async def good(job, shape):
    return shape(label="Moved", found="It went well.", **({"counts": False} if shape is CountedAnswer else {}))


async def until(condition):
    for _ in range(400):
        if condition():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("never happened")


# ---- a team by itself --------------------------------------------------------------------------


async def test_at_most_eight_work_at_once_and_the_rest_wait():
    busy, most, seen = 0, 0, []

    async def answer(job, shape):
        nonlocal busy, most
        busy += 1
        most = max(most, busy)
        await asyncio.sleep(0.005)
        busy -= 1
        return await good(job, shape)

    t = team(20, answer, on_change=seen.append)
    await t.run()
    assert most == 8 and t.finished == 20
    assert [r["status"] for r in seen[0]["subagents"]] == ["waiting"] * 20
    states = [[r["status"] for r in s["subagents"]].count("running") for s in seen]
    assert max(states) == 8
    assert seen[-1]["status"] == "ok" and all(r["started_at"] and r["ended_at"] for r in seen[-1]["subagents"])


async def test_one_that_breaks_or_hangs_leaves_the_others_alone(monkeypatch):
    monkeypatch.setattr(subagents, "MAX_SECONDS", 0.05)

    async def answer(job, shape):
        if job.number == 2:
            raise ConnectionError("no network")
        if job.number == 3:
            await asyncio.sleep(30)
        return shape(label="Lost the appointment for good.", found="No.", counts=job.number == 1)

    t = team(8, answer, counts="lost their appointment")
    await t.run()
    item = t.item()
    assert (item["status"], item["title"]) == ("ok", "Read 6 of 8 calls")
    assert item["summary"] == "1 lost their appointment"
    assert [r["status"] for r in item["subagents"]] == ["done", "failed", "failed", *["done"] * 5]
    assert item["subagents"][1]["found"] == "Could not be read" and item["subagents"][1]["label"] is None
    assert item["subagents"][0]["label"] == "Lost the appointment"  # three words
    assert "Caller 2 (call 2): no answer, it broke." in t.text()


@pytest.mark.parametrize(
    "done, headline",
    [
        ("Read 8 calls", "Read 7 of 8 calls"),
        ("Read the steps", "Read the steps, 1 did not finish"),
        ("Checked version 3", "Checked version 3, 1 did not finish"),
        ("Read 18 calls", "Read 18 calls, 1 did not finish"),
    ],
)
async def test_the_headline_stays_true(done, headline):
    async def answer(job, shape):
        if job.number == 5:
            raise ValueError("nonsense")
        return await good(job, shape)

    t = team(8, answer, done=done)
    await t.run()
    assert t.headline() == headline and t.item()["summary"] is None
    whole = team(8, good, done=done, counts="lost their appointment.")
    await whole.run()
    assert whole.item()["title"] == done and whole.item()["summary"] == "none lost their appointment"


async def test_stopped_midway_says_what_was_done():
    async def answer(job, shape):
        if job.number > 5:
            await asyncio.sleep(30)
        return shape(label="Moved", found="Fine.", counts=job.number <= 2)

    t = team(12, answer, counts="lost their appointment")
    running = asyncio.create_task(t.run())
    while t.finished < 5:
        await asyncio.sleep(0.005)
    running.cancel()
    await asyncio.wait([running])
    item = t.item()
    assert [r["status"] for r in item["subagents"]] == ["done"] * 5 + ["stopped"] * 7
    assert (item["title"], item["summary"]) == ("Read 5 of 12 calls", "2 lost their appointment")
    assert all(r["ended_at"] for r in item["subagents"])


async def test_nothing_finished_counts_nothing():
    async def answer(job, shape):
        raise ConnectionError

    t = team(2, answer, counts="lost their appointment")
    await t.run()
    assert (t.item()["status"], t.item()["title"], t.item()["summary"]) == ("failed", "Read 0 of 2 calls", None)


def test_a_quote_has_to_be_there():
    read = ["31 agent: I have released your old time. Which day would suit you?\n32 caller: That’s bad."]
    assert quoted("I have released your  old time.", read) == "I have released your  old time."
    assert quoted('31 agent: "I have released your old time."', read) == "I have released your old time."
    assert quoted("that's bad", read) == "that's bad"
    assert quoted("I have cancelled your old time.", read) is None
    assert quoted("suit you? 32 caller: That's", read) is None  # over two lines
    assert quoted(None, read) is None and quoted("  ", read) is None


# ---- the runtime ------------------------------------------------------------------------------


def runtime_of(*replies, seen=None):
    left = list(replies)

    async def stream_(messages, info):
        if seen is not None:
            seen.append(messages)
        reply = left.pop(0)
        if isinstance(reply, str):
            yield reply
        else:
            yield {
                i: DeltaToolCall(t, json.dumps(a), tool_call_id=f"c{len(left)}_{i}") for i, (t, a) in enumerate(reply)
            }

    return PydanticRuntime(lambda _name: FunctionModel(stream_function=stream_))


def said_to(messages) -> list[str]:
    return [p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart)]


async def test_the_last_answer_waits_for_what_goes_on():
    let_go = asyncio.Event()

    async def start() -> ToolResult:
        """Start work."""
        run = tool_run()

        async def work():
            await let_go.wait()
            run.progress({"done": 1})
            run.say("It is done.")

        run.go_on(work())
        return ToolResult("Started.")

    seen, told = [], []
    runtime = runtime_of([("start", {})], "Waiting.", "It worked.", seen=seen)
    turn = Turn("Go", "", "m", [start], on_progress=lambda id, fields: told.append((id, fields)))

    async def later():
        await until(lambda: len(seen) == 2)
        await asyncio.sleep(0.02)
        let_go.set()

    waiting = asyncio.create_task(later())
    out = [e async for e in runtime.run(turn)]
    await waiting
    assert out[-1].status == "done" and len(seen) == 3
    assert said_to(seen[2])[-1] == "It is done."
    assert told == [(out[0].id, {"done": 1})]


@pytest.mark.parametrize("how", ["stop", "time", "model"])
async def test_what_goes_on_ends_with_the_turn(how):
    ended = []

    async def start() -> ToolResult:
        """Start work."""

        async def work():
            try:
                await asyncio.sleep(30)
            finally:
                ended.append(True)

        tool_run().go_on(work())
        await asyncio.sleep(0)
        return ToolResult("Started.")

    runtime = runtime_of([("start", {})], *(["Waiting."] if how != "model" else []))  # then it has no answer left
    turn = Turn("Go", "", "m", [start], max_seconds=0.2 if how == "time" else 60)
    if how == "stop":
        asyncio.get_running_loop().call_later(0.2, turn.stop.set)
    out = [e async for e in runtime.run(turn)]
    assert ended == [True]
    assert out[-1].status == {"stop": "stopped", "time": "limit", "model": "error"}[how]


# ---- in a chat --------------------------------------------------------------------------------


class Models:
    """The copilot's model plays `script`, a subagent's `reads`."""

    def __init__(self):
        self.script, self.seen, self.asked, self.given = [], [], [], []
        self.hold: asyncio.Event | None = None

    def __call__(self, name):
        if name == SUBAGENT_MODEL:
            return FunctionModel(self.read)
        return FunctionModel(stream_function=self.copilot)

    async def copilot(self, messages, info):
        self.seen.append(messages)
        reply = self.script.pop(0)
        if isinstance(reply, str):
            yield reply
        else:
            yield {
                i: DeltaToolCall(t, json.dumps(a), tool_call_id=f"c{len(self.seen)}_{i}")
                for i, (t, a) in enumerate(reply)
            }

    async def read(self, messages, info):
        assert get_engine().pool.checkedout() == 0  # nobody holds the database while a model thinks
        prompt = said_to(messages)[0]
        self.asked.append((messages[0].instructions, prompt))
        self.given.append([t.name for t in info.function_tools])
        if self.hold and "099" not in prompt:
            await self.hold.wait()
        line = re.search(r"\n(\d+ agent: .+)", prompt)
        answer = {"label": "Lost appointment", "found": "The old time was cancelled.", "quote": line and line[1]}
        if "counts" in info.output_tools[0].parameters_json_schema["properties"]:
            answer["counts"] = "099" in prompt
        return ModelResponse([ToolCallPart(info.output_tools[0].name, answer)])


@pytest.fixture
async def api(tmp_db, monkeypatch):
    models = Models()
    monkeypatch.setattr(chats, "_runtime", PydanticRuntime(models))
    monkeypatch.setattr(chats, "_live", {})
    monkeypatch.setattr(stream, "_channels", {})
    app = create_app()
    async with app.router.lifespan_context(app):
        import_calls(monkeypatch)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            client.models = models
            yield client


NUMBERS = ("099", "126", "138")


def ask(**kw) -> tuple[str, dict]:
    tasks = [{"task": "Does the caller still have an appointment?", "call": n} for n in NUMBERS]
    fields = {"doing": "Reading 3 calls", "done": "Read 3 calls", "counts": "lost their appointment"}
    return "ask_subagents", {**fields, "tasks": tasks, **kw}


async def send(api) -> str:
    chat_id = (await api.post(f"/api/agents/{CLINIC}/chats", json={})).json()["id"]
    assert (await api.post(f"/api/chats/{chat_id}/messages", json={"text": "Did anyone lose one?"})).status_code == 202
    return chat_id


async def finished(chat_id):
    if live := chats._live.get(chat_id):
        await asyncio.wait_for(asyncio.wait([live.task]), 5)


async def detail(api, chat_id) -> dict:
    return (await api.get(f"/api/chats/{chat_id}")).json()


def sent(item_id) -> list[dict]:
    recent = stream._channels[CLINIC].recent
    return [e for e in recent if e["type"].startswith("item.") and e.get("item", {}).get("id") == item_id]


async def test_the_chat_shows_the_work(api):
    api.models.script = [[ask()], "One did."]
    chat_id = await send(api)
    await finished(chat_id)
    d = await detail(api, chat_id)
    item = d["items"][1]
    assert (item["type"], item["tool"], item["status"]) == ("tool", "ask_subagents", "ok")
    assert (item["title"], item["summary"], item["background"]) == ("Read 3 calls", "1 lost their appointment", False)
    assert item["refs"]["call_ids"] == [f"{CLINIC}-{n}" for n in NUMBERS]
    first = item["subagents"][0]
    assert (first["id"], first["number"], first["call_id"]) == ("s1", 99, f"{CLINIC}-099")
    assert first["title"] and first["title"] != "Call 099"  # the caller's name
    assert (first["status"], first["label"], first["counts"]) == ("done", "Lost appointment", True)
    assert first["asked"] == "Does the caller still have an appointment?"
    assert first["quote"] and not first["quote"].startswith("agent:")

    events = sent(item["id"])
    kinds = [e["type"] for e in events]
    assert kinds[0] == "item.started" and kinds[-1] == "item.completed" and set(kinds[1:-1]) == {"item.updated"}
    assert events[0]["item"]["title"] == "Reading 3 calls" and events[0]["item"]["status"] == "running"
    seen = [[r["status"] for r in e["item"]["subagents"]] for e in events if "subagents" in e["item"]]
    assert ["running"] * 3 in seen and seen[-1] == ["done"] * 3

    answer = next(p.content for p in api.models.seen[1][-1].parts if isinstance(p, ToolReturnPart))
    assert answer.startswith("Read 3 calls, 1 lost their appointment.\n- ") and answer.count("(call ") == 3
    # Each got its own call, the agent it ran on, and nothing to write with.
    assert "clinic_scheduler-099" in api.models.asked[0][1] and "STEPS" in api.models.asked[0][0]
    assert api.models.given[0] == list(tools.READ_ONLY)


async def test_what_they_cost_is_in_the_turns_cost(api):
    api.models.script = [[ask()], "One did."]
    chat_id = await send(api)
    live = chats._live[chat_id]
    await finished(chat_id)
    usage = (await detail(api, chat_id))["chat"]["usage"]
    own, others = live.usage, live.toolbox.spent_by_subagents
    assert len(others) == 3 and all(u.input_tokens for u in others)
    assert usage["input_tokens"] == own.input_tokens + sum(u.input_tokens for u in others)
    theirs = [
        costs.cost_usd(SUBAGENT_MODEL, input_tokens=u.input_tokens, output_tokens=u.output_tokens) for u in others
    ]
    mine = costs.cost_usd(live.turn.model, input_tokens=own.input_tokens, output_tokens=own.output_tokens)
    assert usage["cost_usd"] == pytest.approx(mine + sum(theirs))


async def test_in_the_background_the_copilot_goes_on(api):
    api.models.hold = asyncio.Event()
    api.models.script = [[ask(background=True)], [("read_step", {"step": "transfer"})], "Meanwhile.", "One did."]
    chat_id = await send(api)
    await until(lambda: len(api.models.seen) == 3)
    now = (await detail(api, chat_id))["items"]
    assert [i["type"] for i in now][:3] == ["user", "tool", "tool"]
    assert (now[1]["status"], now[1]["title"], now[1]["background"]) == ("running", "Reading 3 calls", True)
    assert now[2]["status"] == "ok"
    assert (await detail(api, chat_id))["chat"]["run"]["status"] == "running"
    api.models.hold.set()
    await finished(chat_id)
    d = await detail(api, chat_id)
    assert [i["type"] for i in d["items"]] == ["user", "tool", "tool", "text", "text"]
    assert (d["items"][1]["status"], d["items"][1]["title"]) == ("ok", "Read 3 calls")
    assert d["chat"]["run"]["status"] == "done"
    told = [x for m in api.models.seen for x in said_to(m) if x.startswith("[from the app]")]
    assert len(set(told)) == 3 and any("3 of 3 so far" in x for x in told)
    assert sent(d["items"][1]["id"])[-1]["type"] == "item.completed"


@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("how", ["stop", "delete", "close"])
async def test_stopping_ends_them_all(api, background, how):
    api.models.hold = asyncio.Event()
    api.models.script = [[ask(background=background)], "Waiting."]
    chat_id = await send(api)
    item = lambda: next((i for i in chats._live[chat_id].items.values() if i.get("subagents")), None)  # noqa: E731
    await until(lambda: item() and [r["status"] for r in item()["subagents"]] == ["done", "running", "running"])
    if how == "delete":
        assert (await api.delete(f"/api/chats/{chat_id}")).status_code == 204
        with session_scope() as s:
            assert not s.query(ChatItem).filter(ChatItem.chat_id == chat_id).count()
    else:
        if how == "stop":
            await api.post(f"/api/chats/{chat_id}/stop")
            await finished(chat_id)
        else:
            await chats.close_all()
        d = await detail(api, chat_id)
        shown = next(i for i in d["items"] if i["type"] == "tool")
        assert [r["status"] for r in shown["subagents"]] == ["done", "stopped", "stopped"]
        assert (shown["title"], shown["summary"]) == ("Read 1 of 3 calls", "1 lost their appointment")
        assert shown["status"] == "ok" and d["chat"]["run"]["status"] == "stopped"
    assert chat_id not in chats._live
    left = [t for t in asyncio.all_tasks() if "Team" in repr(t)]
    assert not left


async def test_a_reload_in_the_middle_loses_nothing(api):
    api.models.hold = asyncio.Event()
    api.models.script = [[ask(background=True)], "Waiting.", "One did."]
    chat_id = await send(api)
    await until(lambda: len(api.models.asked) == 3)
    shot = await detail(api, chat_id)
    api.models.hold.set()
    await finished(chat_id)
    items = {i["id"]: i for i in shot["items"]}
    for e in list(stream._channels[CLINIC].recent):
        if e["seq"] <= shot["stream"]["seq"]:
            continue
        if e["type"] in ("item.started", "item.updated", "item.completed"):
            items[e["item"]["id"]] = dict(e["item"])
        elif e["type"] == "item.delta":
            items[e["item_id"]]["text"] += e["text"]
    assert sorted(items.values(), key=lambda i: i["order"]) == (await detail(api, chat_id))["items"]


async def test_what_cannot_be_asked_is_said(api):
    box = tools.Toolbox(CLINIC, runtime=chats._runtime)
    offered = {t.__name__: t for t in box.tools()}["ask_subagents"]
    task = subagents.SubagentTask
    assert "1 to 24" in (await offered("a", "b", [])).text
    assert "no call '9999'" in (await offered("a", "b", [task(task="x", call="9999")])).text
    long = "the caller lost their existing appointment"
    assert "at most 5 words" in (await offered("a", "b", [task(task="x", call=NUMBERS[0])], counts=long)).text
    assert "`title`" in (await offered("a", "b", [task(task="x")])).text
    apart = await offered("Reading", "Read", [task(title="Fresh eyes", task="Is the graph clear?")])
    assert apart.ok and "Fresh eyes: Lost appointment." in apart.text
    bare = await offered("Reading", "Read", [task(task="x", call=n) for n in NUMBERS])
    assert bare.text.startswith("Read 3 calls")


async def test_after_twelve_looks_it_has_to_answer():
    async def look() -> ToolResult:
        return ToolResult("seen")

    j = job()
    (tool,) = subagents.looking([look], j)
    results = [await tool() for _ in range(13)]
    assert [r.ok for r in results] == [True] * 12 + [False] and j.read == ["seen"] * 12
    assert "Answer now" in results[-1].text


def test_a_subagent_can_only_read():
    """It gets nothing that writes, simulates, proposes or starts others."""
    writes = {"ask_subagents", "simulate", "save_caller", "propose", "propose_restore", "draft_rules_apart", *tools.OLD}
    assert not writes & set(tools.READ_ONLY)
    assert all(n.startswith(("read_", "search_", "check_")) for n in tools.READ_ONLY)
    assert set(tools.READ_ONLY) < set(tools.OFFERED) and Answer.model_fields.keys() < CountedAnswer.model_fields.keys()
