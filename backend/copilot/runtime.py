#
# What the copilot needs from an agent harness, in our own words. chats.py knows only this, so the
# harness (pydantic_runtime.py) can be swapped without touching chats, the API or the UI.
#
#   async for event in runtime.run(turn):   # TextStarted, TextDelta, TextEnded, ToolStarted, ToolEnded,
#       ...                                 # UsageSoFar, and always one Ended, last, whatever went wrong
#
#   turn.stop.set()                         # ends it soon, status "stopped"
#
#   tool_run().progress({...})              # in a tool: tell whoever shows the turn (turn.on_progress)
#   tool_run().go_on(work())                # in a tool: work the tool doesn't wait for, but the turn's end does
#   tool_run().say("It is done.")           # in that work: a message to the model
#

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Protocol, TypeVar, Union

from pydantic import BaseModel

Shape = TypeVar("Shape", bound=BaseModel)

MAX_TOOL_CALLS = int(os.environ.get("PROSPER_COPILOT_TOOL_CALLS", "40"))  # lower it to see the limit in the app
MAX_SECONDS = 600.0


@dataclass
class ToolResult:
    """What a tool gives back: `text` for the model, the rest for the line in the chat."""

    text: str
    summary: str = ""
    refs: dict[str, Any] = field(default_factory=dict)  # call_ids, step_ids, transition_ids, rule_ids, proposal_id
    ok: bool = True


Tool = Callable[..., Awaitable[ToolResult]]  # its name, signature and docstring are what the model sees


@dataclass
class ToolRun:
    """One call of a tool, for the tool itself. Whatever it let `go_on` ends with the turn, however that ends."""

    progress: Callable[[dict[str, Any]], None] = lambda fields: None
    say: Callable[[str], Any] = lambda text: None
    go_on: Callable[[Coroutine[Any, Any, None]], Any] = asyncio.ensure_future


running_tool: ContextVar[Optional[ToolRun]] = ContextVar("running_tool", default=None)


def tool_run() -> ToolRun:
    """The call the caller is in. Outside a turn: one that nobody listens to."""
    return running_tool.get() or ToolRun()


@dataclass
class Turn:
    prompt: str
    instructions: str
    model: str  # "provider:model"
    tools: list[Tool]
    history: list[Any] = field(default_factory=list)  # what Ended.history gave last time
    context: str = ""  # what goes with the prompt but is not the user's words
    max_tool_calls: int = MAX_TOOL_CALLS
    max_seconds: float = MAX_SECONDS
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    on_progress: Callable[[str, dict[str, Any]], None] = lambda id, fields: None  # the id of ToolStarted


@dataclass
class TextStarted:
    id: str


@dataclass
class TextDelta:
    id: str
    text: str


@dataclass
class TextEnded:
    id: str


@dataclass
class ToolStarted:
    id: str
    tool: str
    input: dict[str, Any]


@dataclass
class ToolEnded:
    id: str
    result: ToolResult


@dataclass
class Usage:
    input_tokens: int = 0  # cached ones included
    cached_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    written_tokens: int = 0  # written to the cache, which costs more; in input_tokens too


@dataclass
class UsageSoFar:
    usage: Usage


@dataclass
class Ended:
    status: Literal["done", "stopped", "limit", "error"]
    history: list[Any]  # JSON, ready for the next turn, however this one ended
    usage: Usage
    error: Optional[str] = None
    used_up: Literal["tools", "time"] = "tools"  # with status "limit"


Event = Union[TextStarted, TextDelta, TextEnded, ToolStarted, ToolEnded, UsageSoFar, Ended]


class Runtime(Protocol):
    def run(self, turn: Turn) -> AsyncIterator[Event]: ...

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
        """One question to a model that knows nothing of the chat, answered in the given shape. `spent` gets what it
        used, also when it breaks or is cancelled."""
        ...
