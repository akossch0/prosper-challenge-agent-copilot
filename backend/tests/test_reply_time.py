"""What keeps a spoken reply from waiting for nothing (app/turns.py, AgentBuilder.ask_first)."""

import asyncio

import pytest
from pipecat.audio.turn.base_turn_analyzer import EndOfTurnState
from pipecat.frames.frames import TranscriptionFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.turns.user_start.vad_user_turn_start_strategy import VADUserTurnStartStrategy
from pipecat.turns.user_turn_controller import UserTurnController
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.utils.asyncio.task_manager import TaskManager, TaskManagerParams

from agent_builder import compile_agent
from app.llm import create_llm
from app.turns import CallerTurnStop
from tests.helpers import FakeFlowManager, minimal


class Ear:
    """The turn model: says whether the sentence sounded finished."""

    params = None

    def __init__(self, state):
        self.state = state

    def update_vad_start_secs(self, _):
        pass

    async def analyze_end_of_turn(self):
        return self.state, None

    async def cleanup(self):
        pass


async def hear(*frames, state=EndOfTurnState.COMPLETE, wait=0.3):
    """Feed the frames (a number is a pause) to a turn; returns how often it ended."""
    tasks = TaskManager()
    tasks.setup(TaskManagerParams(loop=asyncio.get_running_loop()))
    stop = CallerTurnStop(turn_analyzer=Ear(state), no_words_s=0.3)
    turns = UserTurnController(user_turn_strategies=UserTurnStrategies(start=[VADUserTurnStartStrategy()], stop=[stop]))
    ended = []

    @turns.event_handler("on_user_turn_stopped")
    async def on_stopped(_controller, strategy, _params):
        ended.append(strategy)

    await turns.setup(tasks)
    for frame in frames:
        await (asyncio.sleep(frame) if isinstance(frame, float) else turns.process_frame(frame))
    await asyncio.sleep(wait)
    await turns.cleanup()
    return len(ended)


def started():
    return VADUserStartedSpeakingFrame(start_secs=0.2)


def stopped():
    return VADUserStoppedSpeakingFrame(stop_secs=0.2)


def words(text="Please."):
    return TranscriptionFrame(text, "", "", finalized=True)


async def test_a_complete_turn_without_words_ends_soon():
    assert await hear(started(), stopped(), wait=0.05) == 0
    assert await hear(started(), stopped()) == 1


async def test_a_caller_who_goes_on_or_has_not_finished_keeps_the_turn():
    assert await hear(started(), stopped(), 0.05, started()) == 0
    assert await hear(started(), stopped(), state=EndOfTurnState.INCOMPLETE) == 0


async def test_a_turn_with_words_ends_once_as_before():
    assert await hear(started(), stopped(), words(), wait=0.02) == 1
    assert await hear(started(), stopped(), words()) == 1


# ---- the model round that could only be refused ----------------------------------------------


ONWARD = [("go_c", "c"), ("again", "b")]


def request(compiled, fm) -> dict:
    """What the model is sent next."""
    llm = create_llm("gpt-6.1-terra", api_key="test", ask_first=compiled.ask_first)
    tools = [{"type": "function", "function": {"name": "go_b"}}]
    return llm.build_chat_completion_params({"messages": fm.messages, "tools": tools})


def free(params: dict, fm) -> bool:
    """Whether the model may call something, and hears nothing extra."""
    return "tool_choice" not in params and params["messages"] == fm.messages


async def test_a_step_that_can_only_ask_is_told_so_until_the_caller_answers():
    """Exactly when the runtime would refuse the transition, and with the same words."""
    doc = minimal()
    doc["nodes"][1].update(end=False, edges=[{"function": f, "description": "", "target": t} for f, t in ONWARD])
    doc["nodes"].append({"name": "c", "task_messages": [{"role": "developer", "content": "Bye."}], "end": True})
    compiled = compile_agent(doc)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    first = {f.name: f for f in compiled.initial_node["functions"]}
    fm.caller_says("I'm Dana, and I'd like to go on to c.")
    assert free(request(compiled, fm), fm)
    _, b = await first["go_b"].handler({"x": "1"}, fm)
    await fm.set_node(b)
    funcs = {f.name: f for f in b["functions"]}

    params = request(compiled, fm)
    refused, _ = await funcs["go_c"].handler({}, fm)
    assert params["tool_choice"] == "none" and refused["status"] == "refused"
    assert params["messages"] == [*fm.messages, {"role": "developer", "content": refused["reason"]}]

    fm.caller_says("Yes.")
    assert free(request(compiled, fm), fm)
    # A retry of the same step keeps what the caller said in it.
    _, again = await funcs["again"].handler({}, fm)
    await fm.set_node(again)
    assert free(request(compiled, fm), fm)
    result, end = await funcs["go_c"].handler({}, fm)
    assert result["status"] == "success"
    await fm.set_node(end)
    assert free(request(compiled, fm), fm)  # an end step has nothing to ask


async def test_the_first_step_and_a_step_with_tools_are_left_alone():
    compiled = compile_agent(minimal())
    fm = FakeFlowManager(messages=[])
    await compiled.initialize(fm)
    assert free(request(compiled, fm), fm)

    doc = minimal()
    doc["nodes"][0]["tools"] = ["find_open_slots"]
    compiled = compile_agent(doc)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    assert free(request(compiled, fm), fm)


# ---- fast mode -------------------------------------------------------------------------------


def answering(monkeypatch, llm, refuse):
    """OpenAI, refusing a request with the status `refuse(params)` gives. Returns the speeds asked for."""
    import httpx
    from openai import APIStatusError

    asked = []

    async def create(**params):
        asked.append(params.get("service_tier"))
        if status := refuse(params):
            request = httpx.Request("POST", "https://api.openai.com")
            raise APIStatusError("no", response=httpx.Response(status, request=request), body=None)

        async def stream():
            return
            yield

        return stream()

    monkeypatch.setattr(llm._client.chat.completions, "create", create)
    return asked


async def test_only_a_call_that_asks_for_fast_mode_gets_it(monkeypatch):
    from app import settings

    assert not request(compile_agent(minimal()), FakeFlowManager())["service_tier"]
    assert settings.voice_fast()
    monkeypatch.setenv("PROSPER_VOICE_FAST", "0")
    assert not settings.voice_fast()


async def test_a_call_goes_on_at_normal_speed_when_fast_mode_is_refused(monkeypatch):
    llm = create_llm("gpt-6.1-terra", api_key="test", fast=True)
    asked = answering(monkeypatch, llm, lambda p: 400 if p.get("service_tier") == "fast" else None)
    await llm.get_chat_completions(LLMContext())
    await llm.get_chat_completions(LLMContext())
    assert [a == "fast" for a in asked] == [True, False, False]  # asked once in a call


@pytest.mark.parametrize("status", [401, 402])
async def test_a_refusal_that_is_not_about_speed_is_not_tried_again(monkeypatch, status):
    llm = create_llm("gpt-6.1-terra", api_key="test", fast=True)
    asked = answering(monkeypatch, llm, lambda p: status)
    with pytest.raises(Exception, match="no"):
        await llm.get_chat_completions(LLMContext())
    assert asked == ["fast"]
