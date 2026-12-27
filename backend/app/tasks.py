#
# What is running in this process, in one place: background tasks, and the calls that are
# live on an agent.
#
#   task = spawn(run_batch(id), name="batch-1", kind="batch")   # kept alive until it finishes
#   running("batch")                                            # the tasks of a kind
#
#   hold = hold_agent(agent_id, "text", recorder)   # a live call: from its start ...
#   release(hold)                                   # ... until it is over
#   with holding(agent_id, "voice", recorder): ...
#   holds_on(agent_id)                              # who holds the agent now
#
# A live test call, voice or text, holds its agent: the draft should not change under it.
# Simulated calls (batches) never do. The UI enforces the lock; nothing here refuses
# an edit.
#

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Optional

if TYPE_CHECKING:
    from .recorder import CallRecorder

# ---- background tasks -----------------------------------------------------------------

_tasks: dict[asyncio.Task, str] = {}  # task -> kind; the reference keeps a running task from being collected


def spawn(coro: Coroutine[Any, Any, Any], *, name: str, kind: str) -> asyncio.Task:
    """Run `coro` in the background on the current event loop."""
    task = asyncio.create_task(coro, name=name)
    _tasks[task] = kind
    task.add_done_callback(lambda t: _tasks.pop(t, None))
    return task


def running(kind: Optional[str] = None) -> list[asyncio.Task]:
    return [t for t, k in list(_tasks.items()) if kind is None or k == kind]


# ---- live calls on an agent -----------------------------------------------------------


@dataclass(eq=False)
class Hold:
    agent_id: Optional[str]  # None: the example agent, which is not stored
    kind: Literal["voice", "text"]
    recorder: CallRecorder

    @property
    def call_id(self) -> Optional[str]:
        """None while the call is still opening."""
        return self.recorder.call_id


_holds: list[Hold] = []


def hold_agent(agent_id: Optional[str], kind: Literal["voice", "text"], recorder: CallRecorder) -> Hold:
    hold = Hold(agent_id, kind, recorder)
    _holds.append(hold)
    return hold


def release(hold: Hold) -> None:
    """Idempotent."""
    if hold in _holds:
        _holds.remove(hold)


@contextmanager
def holding(agent_id: Optional[str], kind: Literal["voice", "text"], recorder: CallRecorder) -> Iterator[Hold]:
    hold = hold_agent(agent_id, kind, recorder)
    try:
        yield hold
    finally:
        release(hold)


def holds_on(agent_id: str, kind: Optional[str] = None) -> list[Hold]:
    """The live calls on an agent. Read from other threads too (sync routes), hence the copy."""
    return [h for h in list(_holds) if h.agent_id == agent_id and kind in (None, h.kind)]
