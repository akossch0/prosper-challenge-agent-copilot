"""What the app says a call or a turn cost has to be what OpenAI bills, writing to its cache included."""

from types import SimpleNamespace as Obj

import pytest

from app import costs

DETAILS = {"cached_tokens": 400, "cache_write_tokens": 500}
BILLED = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100, "prompt_tokens_details": DETAILS}


def usage():
    return Obj(**{**BILLED, "prompt_tokens_details": Obj(**DETAILS)}, completion_tokens_details=None)


@pytest.mark.parametrize("model", ["gpt-6.2-sol", "gpt-6.1-terra"])
def test_many_requests_cost_what_they_do_one_by_one(model):
    """A long turn adds up to more tokens than one request of the dearer, long kind has."""
    one = {"input_tokens": 30_000, "output_tokens": 700, "cached_tokens": 24_000, "written_tokens": 4_000}
    turn = {k: 20 * n for k, n in one.items()}
    assert costs.cost_usd(model, **turn) == pytest.approx(20 * costs.cost_usd(model, **one))


async def test_the_agents_side_counts_cache_writes(monkeypatch):
    """Pipecat leaves them out, so they are read off the reply on its way through."""
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.services.openai.llm import OpenAILLMService

    from app.llm import create_llm

    closed, seen = [], []

    class Stream:
        async def __aiter__(self):
            yield Obj(usage=None, model="gpt-6.1-terra", choices=[])
            yield Obj(usage=usage(), model="gpt-6.1-terra", choices=[])

        async def close(self):
            closed.append(True)

    async def reply(self, context):
        return Stream()

    async def metrics(self, tokens):
        seen.append(tokens)

    monkeypatch.setattr(OpenAILLMService, "get_chat_completions", reply)
    monkeypatch.setattr(OpenAILLMService, "start_llm_usage_metrics", metrics)
    await create_llm("gpt-6.1-terra", api_key="none")._process_context(LLMContext([]))
    (tokens,) = seen
    assert (tokens.cache_read_input_tokens, tokens.cache_creation_input_tokens) == (400, 500) and closed == [True]


def test_the_copilots_own_turn_counts_them_too():
    from copilot.pydantic_runtime import _usage

    turn = _usage(
        Obj(
            usage=Obj(input_tokens=1000, cache_read_tokens=400, cache_write_tokens=500, output_tokens=100, tool_calls=2)
        )
    )
    assert (turn.written_tokens, turn.tool_calls) == (500, 2)
