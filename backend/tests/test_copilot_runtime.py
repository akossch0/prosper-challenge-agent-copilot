"""The runtime on Pydantic AI, with a scripted model: our events come out, and every way a turn can
end leaves a history the next turn can go on from."""

import asyncio

import pytest
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from copilot.pydantic_runtime import NOT_RUN, PydanticRuntime
from copilot.runtime import (
    Ended,
    TextDelta,
    TextEnded,
    TextStarted,
    ToolEnded,
    ToolResult,
    ToolStarted,
    Turn,
    UsageSoFar,
)


def scripted(*replies):
    """A model that gives these replies in turn: a string, or a list of (tool, json args). An exception is raised."""
    seen: list[list] = []
    left = list(replies)

    async def stream(messages, info):
        seen.append(messages)
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            for word in reply.split(" "):
                yield word + " "
        else:
            yield {
                i: DeltaToolCall(name=t, json_args=a, tool_call_id=f"c{len(seen)}_{i}")
                for i, (t, a) in enumerate(reply)
            }

    return PydanticRuntime(lambda _name: FunctionModel(stream_function=stream)), seen


async def look(what: str) -> ToolResult:
    """Look at something."""
    if what == "forever":
        await asyncio.sleep(30)
    if what == "broken":
        raise RuntimeError("out of order")
    return ToolResult(f"saw {what}", f"Saw {what}", {"call_ids": [what]}, ok=what != "nothing")


def turn(prompt="Go", history=(), **kw) -> Turn:
    return Turn(prompt=prompt, instructions="Be brief.", model="m", tools=[look], history=list(history), **kw)


async def events_of(runtime, t):
    return [e async for e in runtime.run(t)]


async def test_text_and_tools_become_our_events():
    runtime, _ = scripted([("look", '{"what": "a"}')], "All done.")
    out = await events_of(runtime, turn())
    so_far = [e for e in out if isinstance(e, UsageSoFar)]
    assert len(so_far) == 1 and so_far[0].usage.input_tokens > 0  # after each tool, so the UI can show the cost
    out = [e for e in out if e not in so_far]
    assert [type(e) for e in out[:3]] == [ToolStarted, ToolEnded, TextStarted]
    assert out[0].tool == "look" and out[0].input == {"what": "a"} and out[0].id == out[1].id
    assert (out[1].result.text, out[1].result.summary) == ("saw a", "Saw a")
    assert out[1].result.refs == {"call_ids": ["a"]} and out[1].result.ok
    assert "".join(e.text for e in out if isinstance(e, TextDelta)).strip() == "All done."
    assert isinstance(out[-2], TextEnded) and isinstance(out[-1], Ended) and out[-1].status == "done"
    assert out[-1].usage.tool_calls == 1 and out[-1].usage.input_tokens > 0


async def test_the_next_turn_remembers_and_has_fresh_instructions():
    runtime, seen = scripted("Hello.", "Again.")
    first = (await events_of(runtime, turn("One")))[-1]
    t = turn("Two", first.history)
    t.instructions = "New summary."
    await events_of(runtime, t)
    said = [p.content for m in seen[1] for p in m.parts if isinstance(p, UserPromptPart)]
    assert said == ["One", "Two"] and seen[1][-1].instructions == "New summary."


async def test_wrong_arguments_and_broken_tools_do_not_end_the_turn():
    runtime, _ = scripted(
        [("look", "{}")], [("look", '{"what": "broken"}')], [("look", '{"what": "nothing"}')], "Sorry."
    )
    out = await events_of(runtime, turn())
    results = [e.result for e in out if isinstance(e, ToolEnded)]
    assert [r.ok for r in results] == [False, False, False]
    assert (
        "Field required" in results[0].text and "out of order" in results[1].text and results[2].text == "saw nothing"
    )
    assert out[-1].status == "done"


@pytest.mark.parametrize(
    "how, replies, status",
    [
        ("stop", [[("look", '{"what": "a"}'), ("look", '{"what": "forever"}')]], "stopped"),
        ("time", [[("look", '{"what": "forever"}')]], "limit"),
        ("tools", [[("look", '{"what": "a"}')], [("look", '{"what": "b"}')], [("look", '{"what": "c"}')]], "limit"),
        ("model", [[("look", '{"what": "a"}')], ConnectionError("no network")], "error"),
    ],
)
async def test_a_turn_cut_short_can_be_continued(how, replies, status):
    runtime, seen = scripted(*replies, "Going on.")
    t = turn()
    t.max_seconds = 1 if how == "time" else 60
    t.max_tool_calls = 2 if how == "tools" else 40

    async def cut_short():
        async for ended in runtime.run(t):
            if how == "stop" and isinstance(ended, ToolStarted):
                t.stop.set()  # once a tool runs, however slow the machine is
        return ended

    ended = await asyncio.wait_for(cut_short(), 10)
    assert isinstance(ended, Ended) and ended.status == status
    assert (ended.error is not None) == (status == "error")
    again = await events_of(runtime, turn("Continue", ended.history))
    assert again[-1].status == "done", again[-1].error
    calls = [p.tool_call_id for m in seen[-1] for p in m.parts if type(p).__name__ == "ToolCallPart"]
    answers = {p.tool_call_id: p.content for m in seen[-1] for p in m.parts if isinstance(p, ToolReturnPart)}
    assert sorted(calls) == sorted(answers)
    assert (NOT_RUN in answers.values()) == (status != "error")


async def test_an_error_before_the_first_answer_keeps_the_old_history():
    runtime, _ = scripted("Hello.", ConnectionError("no network"), "Back.")
    first = (await events_of(runtime, turn("One")))[-1]
    broken = (await events_of(runtime, turn("Two", first.history)))[-1]
    assert broken.status == "error" and "no network" in broken.error
    assert (await events_of(runtime, turn("Three", broken.history)))[-1].status == "done"
