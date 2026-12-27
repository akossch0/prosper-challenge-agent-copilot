# What model usage costs, from the public price list Pydantic AI ships (genai-prices). None when a model has no price.

from __future__ import annotations

from typing import Optional

from genai_prices import Usage, calc_price

EMPTY_USAGE = {"prompt_tokens": 0, "cached_tokens": 0, "written_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
ORDINARY_REQUEST = 100_000


def cost_usd(
    model: str, *, input_tokens: int, output_tokens: int, cached_tokens: int = 0, written_tokens: int = 0
) -> Optional[float]:
    """`model` is a bare OpenAI name or "provider:name". `input_tokens` includes the cached ones and those written to
    the cache, which cost more than plain ones.

    The tokens are a sum over many requests. OpenAI asks more for one very long request, and none of ours is, so a big
    sum is priced as several ordinary requests."""
    provider, _, name = model.rpartition(":")
    parts = input_tokens // ORDINARY_REQUEST + 1
    usage = Usage(
        input_tokens=input_tokens / parts,
        cache_read_tokens=cached_tokens / parts,
        cache_write_tokens=written_tokens / parts,
        output_tokens=output_tokens / parts,
    )
    try:
        return float(calc_price(usage, name, provider_id=provider or "openai").total_price) * parts
    except LookupError:
        return None


def of_call(model: str, usage: dict) -> Optional[float]:
    """One side of a simulated call, from the usage it added up (EMPTY_USAGE)."""
    return cost_usd(
        model,
        input_tokens=usage["prompt_tokens"],
        cached_tokens=usage["cached_tokens"],
        written_tokens=usage["written_tokens"],
        output_tokens=usage["completion_tokens"],
    )


def add(*costs: Optional[float]) -> Optional[float]:
    """The sum, or None when any part is unknown."""
    return None if any(c is None for c in costs) else sum(costs)
