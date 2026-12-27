#
# The agent's LLM service, built the same way for the voice bot and the text harness.
#
# The gpt-5 and gpt-6 families reason by default, and /v1/chat/completions (what
# Pipecat's OpenAILLMService uses) refuses function tools with reasoning on:
#   "Function tools with reasoning_effort are not supported for gpt-6-luna in
#    /v1/chat/completions ... set reasoning_effort to 'none'."
# Every agent has tools (transitions), so those models run with reasoning_effort "none",
# which is also what a voice turn wants for latency. Older models reject the parameter,
# so it is only sent to the families that need it.
#
# Parallel tool calls are off whenever tools are sent: a response that carried a transition
# and a step tool would otherwise run both, and the tool result and the new step would each
# start an inference (two agent replies with no caller turn in between). The parameter is
# only sent with tools, since the API refuses it without them.
#
# `ask_first` says when every transition would be refused because the caller has not answered yet
# (AgentBuilder.ask_first). Then the model hears the reason at once and may only speak. Trying the
# transition first costs a whole model round, about 2 s of silence in a voice call. The reason has to
# go with it: with the transitions merely switched off, the model told a caller it could not book.
#
# `fast` asks for OpenAI's fast mode: the same model, sooner, at twice the price. Only spoken calls do
# (settings.voice_fast). If OpenAI refuses, the call goes on at normal speed.
#
# Pipecat leaves out of its usage the tokens OpenAI writes to its cache, which cost more than
# plain ones. They are read off the reply as it passes, for the cost of simulated calls.
#

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

from loguru import logger

from .settings import openai_api_key

REASONING_NONE_PREFIXES = ("gpt-5", "gpt-6")


def extra_params(model: str) -> dict:
    """Extra chat-completion parameters for `model`."""
    if model.startswith(REASONING_NONE_PREFIXES):
        return {"reasoning_effort": "none"}
    return {}


def with_serial_tool_calls(params: dict) -> dict:
    """`params` with parallel_tool_calls off when the request carries tools."""
    tools = params.get("tools")
    if isinstance(tools, list) and tools:
        params["parallel_tool_calls"] = False
    return params


def is_call_ending_error(frame) -> bool:
    """Whether an ErrorFrame ends the call as an error: a fatal error, or one the LLM raised.

    Other services report recoverable problems as non-fatal ErrorFrames (an STT warning, a
    websocket that failed to close at the end) while the call goes on; those are recorded
    as events but do not decide the outcome.
    """
    from pipecat.services.llm_service import LLMService

    return bool(getattr(frame, "fatal", False)) or isinstance(getattr(frame, "processor", None), LLMService)


def openai_client():
    """The one place an OpenAI client is made (simulated caller, provenance judge)."""
    from openai import AsyncOpenAI

    return AsyncOpenAI(api_key=openai_api_key())


class _Reply:
    """A streamed reply, passed on as it is. Notes how many tokens OpenAI wrote to its cache."""

    def __init__(self, stream: Any):
        self._stream, self._chunks = stream, stream.__aiter__()
        self.written_tokens = 0

    def __aiter__(self) -> _Reply:
        return self

    async def __anext__(self) -> Any:
        chunk = await self._chunks.__anext__()
        if chunk.usage and chunk.usage.prompt_tokens_details:
            self.written_tokens = getattr(chunk.usage.prompt_tokens_details, "cache_write_tokens", 0) or 0
        return chunk

    async def aclose(self) -> None:  # Pipecat closes the iterator, then the stream
        if hasattr(self._chunks, "aclose"):
            await self._chunks.aclose()

    async def close(self) -> None:
        end = getattr(self._stream, "close", None) or getattr(self._stream, "aclose", None)
        if end is not None:
            await end()


def create_llm(
    model: str,
    api_key: Optional[str] = None,
    ask_first: Optional[Callable[[list], Optional[str]]] = None,
    fast: bool = False,
):
    """An OpenAILLMService for `model` with the parameters it needs."""
    from openai import APIStatusError
    from pipecat.services.openai.llm import OpenAILLMService

    class _AgentLLM(OpenAILLMService):
        _fast = fast

        def build_chat_completion_params(self, params_from_context):
            params = with_serial_tool_calls(super().build_chat_completion_params(params_from_context))
            reason = ask_first(params["messages"]) if ask_first and params.get("tools") else None
            if reason:  # for this request only, the context stays as it is
                params["messages"] = [*params["messages"], {"role": "developer", "content": reason}]
                params["tool_choice"] = "none"
            if self._fast:
                params["service_tier"] = "fast"
            return params

        async def get_chat_completions(self, context):
            try:
                stream = await super().get_chat_completions(context)
            except APIStatusError as e:
                if not self._fast or e.status_code in (401, 402):  # the key or the budget: speed is not the reason
                    raise
                logger.warning(f"No fast mode for the rest of this call: {e}")
                self._fast = False
                stream = await super().get_chat_completions(context)
            self._reply = _Reply(stream)
            return self._reply

        async def start_llm_usage_metrics(self, tokens):
            tokens.cache_creation_input_tokens = self._reply.written_tokens
            await super().start_llm_usage_metrics(tokens)

    return _AgentLLM(
        api_key=api_key or openai_api_key(),
        settings=OpenAILLMService.Settings(model=model, extra=extra_params(model)),
    )
