#
# The runtime on Pydantic AI (2.31, held there by Pipecat's OpenAI version; see pyproject.toml).
#
# What it takes care of:
#   - its stream events become ours
#   - a stop or the time limit cancels the run; the tool limit ends it before the next call
#   - the history of a run cut short holds tool calls without an answer, and Pydantic AI refuses to
#     go on from that: they are answered with "not run" (_closed)
#   - a tool that fails tells the model why, and never ends the turn
#   - work a tool let go on: the last answer waits for it, and it is cancelled when the turn ends early
#

from __future__ import annotations

import asyncio
import functools
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any, Literal, Optional

from loguru import logger
from pydantic_ai import (
    Agent,
    AgentRunResultEvent,
    CancellationToken,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessagesTypeAdapter,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RunCancelled,
    RunContext,
    RunUsage,
    TextPartDelta,
    ToolReturn,
    UsageLimitExceeded,
    UsageLimits,
)
from pydantic_ai import Tool as PydanticTool
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import Model

from app.settings import openai_api_key

from .runtime import (
    Ended,
    Event,
    Shape,
    TextDelta,
    TextEnded,
    TextStarted,
    Tool,
    ToolEnded,
    ToolResult,
    ToolRun,
    ToolStarted,
    Turn,
    Usage,
    UsageSoFar,
    running_tool,
)

NOT_RUN = "Not run: the turn ended before this call finished."
CONTEXT = "\n\n--- Added by the app, not written by the user ---\n"
TOOL_RETRIES = 4  # how often the model may correct arguments that don't fit, per tool


def make_model(name: str) -> Model | str:
    """ "openai:..." with our key and nothing stored at OpenAI. Other providers read their own environment."""
    provider, _, model = name.partition(":")
    if provider != "openai":
        return name
    from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
    from pydantic_ai.providers.openai import OpenAIProvider

    return OpenAIResponsesModel(
        model,
        provider=OpenAIProvider(api_key=openai_api_key()),
        settings=OpenAIResponsesModelSettings(openai_store=False, openai_reasoning_effort="medium"),
    )


class _ToolRuns(AbstractCapability[Any]):
    """Gives every tool its ToolRun, and keeps the work they let go on."""

    def __init__(self, turn: Turn):
        self.turn = turn
        self.work: set[asyncio.Task] = set()

    @classmethod
    def get_serialization_name(cls) -> Optional[str]:
        return None

    async def wrap_tool_execute(self, ctx: RunContext[Any], *, call, tool_def, args, handler) -> Any:
        def progress(fields: dict[str, Any]) -> None:
            self.turn.on_progress(call.tool_call_id, fields)

        token = running_tool.set(ToolRun(progress, ctx.enqueue, self._go_on))
        try:
            return await handler(args)
        finally:
            running_tool.reset(token)

    def _go_on(self, work) -> None:
        self.work.add(asyncio.create_task(work))

    async def wait(self, text: str) -> str:
        """The model wants to end. What the work says meanwhile reaches it, and it answers again."""
        while going := [t for t in self.work if not t.done()]:
            await asyncio.wait(going)
        return text

    async def end(self) -> None:
        for task in self.work:
            task.cancel()
        await asyncio.gather(*self.work, return_exceptions=True)


class PydanticRuntime:
    def __init__(self, model_factory: Callable[[str], Model | str] = make_model):
        self._model = model_factory

    async def run(self, turn: Turn) -> AsyncIterator[Event]:
        runs = _ToolRuns(turn)
        agent = Agent(
            self._model(turn.model),
            instructions=turn.instructions,
            tools=[_tool(t) for t in turn.tools],
            retries=TOOL_RETRIES,
            capabilities=[runs],
        )
        agent.output_validator(runs.wait)
        history = ModelMessagesTypeAdapter.validate_python(turn.history)
        token = CancellationToken()
        watch = asyncio.create_task(_cancel_when_due(turn, token))
        stream = None
        messages: Optional[list[ModelMessage]] = None
        status, error, used_up = "done", None, "tools"
        try:
            async with agent.run_stream_events(
                f"{turn.prompt}{CONTEXT}{turn.context}" if turn.context else turn.prompt,
                message_history=history,
                cancellation_token=token,
                # One request more than there can be tool calls, so the tool limit is the one that is hit.
                usage_limits=UsageLimits(tool_calls_limit=turn.max_tool_calls, request_limit=turn.max_tool_calls + 5),
            ) as stream:
                texts: dict[int, str] = {}  # part index -> our id, within one model response
                count = 0
                async for event in stream:
                    if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                        count += 1
                        texts[event.index] = f"t{count}"
                        yield TextStarted(texts[event.index])
                        if event.part.content:
                            yield TextDelta(texts[event.index], event.part.content)
                    elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                        yield TextDelta(texts[event.index], event.delta.content_delta)
                    elif isinstance(event, PartEndEvent) and isinstance(event.part, TextPart):
                        yield TextEnded(texts.pop(event.index))
                    elif isinstance(event, FunctionToolCallEvent):
                        yield ToolStarted(event.part.tool_call_id, event.part.tool_name, _args(event.part))
                    elif isinstance(event, FunctionToolResultEvent):
                        yield ToolEnded(event.part.tool_call_id, _result(event.part))
                        yield UsageSoFar(_usage(stream))
                    elif isinstance(event, AgentRunResultEvent):
                        messages = event.result.all_messages()
        except RunCancelled as e:
            status = "stopped" if turn.stop.is_set() else "limit"
            used_up = "time"
            messages = e.all_messages()
        except UsageLimitExceeded:
            status = "limit"
        except Exception as e:  # a model or network error: the turn ends, the chat goes on
            logger.warning(f"[copilot] the turn broke: {type(e).__name__}: {e}")
            status, error = "error", f"{type(e).__name__}: {e}"
        finally:
            watch.cancel()
            await runs.end()
        if messages is None:
            messages = _messages(stream) or history
        yield Ended(
            status=status,
            history=ModelMessagesTypeAdapter.dump_python(_closed(messages), mode="json"),
            usage=_usage(stream),
            error=error,
            used_up=used_up,
        )

    async def answer(
        self,
        model: str,
        instructions: str,
        prompt: str,
        shape: type[Shape],
        *,
        effort: Literal["low", "medium", "high"] = "medium",
        tools: Sequence[Tool] = (),
        spent: Optional[list[Usage]] = None,
    ) -> tuple[Shape, Usage]:
        agent = Agent(
            self._model(model),
            instructions=instructions,
            output_type=shape,
            tools=[_tool(t) for t in tools],
            retries=2,
            model_settings={"openai_reasoning_effort": effort},
        )
        used = RunUsage()
        try:
            result = await agent.run(prompt, usage=used)
        finally:
            if spent is not None:
                spent.append(_usage_of(used))
        return result.output, _usage_of(used)


async def _cancel_when_due(turn: Turn, token: CancellationToken) -> None:
    try:
        await asyncio.wait_for(turn.stop.wait(), timeout=turn.max_seconds)
    except TimeoutError:
        pass
    token.cancel()


def _tool(tool: Tool) -> PydanticTool:
    @functools.wraps(tool)
    async def call(*args: Any, **kwargs: Any) -> ToolReturn:
        try:
            result = await tool(*args, **kwargs)
        except Exception as e:  # our bug or a service that is down; the model can still say so
            logger.exception(f"[copilot] {tool.__name__} broke")
            result = ToolResult(f"The tool broke: {type(e).__name__}: {e}", summary="It broke", ok=False)
        return ToolReturn(
            return_value=result.text, metadata={"summary": result.summary, "refs": result.refs, "ok": result.ok}
        )

    return PydanticTool(call, name=tool.__name__)


def _args(part: ToolCallPart) -> dict[str, Any]:
    try:
        return part.args_as_dict()
    except ValueError:  # not JSON; the model is told and tries again
        return {"raw": str(part.args)}


def _result(part: Any) -> ToolResult:
    if isinstance(part, ToolReturnPart):
        about = part.metadata or {}
        return ToolResult(
            str(part.content),
            about.get("summary", ""),
            about.get("refs", {}),
            about.get("ok", part.outcome == "success"),
        )
    # The arguments did not fit; the model reads why and tries again.
    return ToolResult(part.model_response(), summary="The input didn't fit, trying again", ok=False)


def _messages(stream: Any) -> Optional[list[ModelMessage]]:
    try:
        return stream.all_messages()
    except Exception:  # it broke before the first request
        return None


def _closed(messages: list[ModelMessage]) -> list[ModelMessage]:
    """The history with every tool call answered."""
    answered = {
        p.tool_call_id for m in messages if isinstance(m, ModelRequest) for p in m.parts if hasattr(p, "tool_call_id")
    }
    out: list[ModelMessage] = []
    for i, message in enumerate(messages):
        out.append(message)
        if not isinstance(message, ModelResponse):
            continue
        open_calls = [p for p in message.parts if isinstance(p, ToolCallPart) and p.tool_call_id not in answered]
        if open_calls:
            notes = [ToolReturnPart(p.tool_name, NOT_RUN, tool_call_id=p.tool_call_id) for p in open_calls]
            following = messages[i + 1] if i + 1 < len(messages) else None
            if isinstance(following, ModelRequest):  # some calls of this response were answered: join them
                following.parts = [*notes, *following.parts]
            else:
                out.append(ModelRequest(parts=notes))
    return out


def _usage(stream: Any) -> Usage:
    try:
        return _usage_of(stream.usage)
    except Exception:
        return Usage()


def _usage_of(u: RunUsage) -> Usage:
    return Usage(u.input_tokens, u.cache_read_tokens, u.output_tokens, u.tool_calls, u.cache_write_tokens)
