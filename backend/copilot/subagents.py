#
# Subagents: the copilot has others read for it, side by side, and gets their short answers.
#
#   team = Team(jobs, answer=..., doing="Reading 8 calls", done="Read 8 calls", counts="lost their appointment")
#   await team.run()        # ends when all have; cancelled, those not done are `stopped`
#   team.text()             # the answers for the copilot
#
# `on_change` gets the chat item's fields whenever one starts or ends. A subagent only reads: which tools it
# has is decided in tools.py (READ_ONLY). One that breaks or takes too long leaves the others alone.
#

from __future__ import annotations

import asyncio
import functools
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from loguru import logger
from pydantic import BaseModel, Field

from app.db import iso, utcnow

from .runtime import Tool, ToolResult

MAX_TASKS = 24
MAX_PARALLEL = 8
MAX_TOOL_CALLS = 12
MAX_SECONDS = 90.0

INSTRUCTIONS = """\
You read for the copilot of a clinic's phone agent and answer one task. Go by what the text shows, not by what you \
would expect. A call's lines start with their number. You see the agent below: its persona, its guidelines, and its \
steps with their transitions. Use the tools only for what you were not given. If you can't tell, say so."""


class SubagentTask(BaseModel):
    title: str = Field(default="", description="A name for its row in the chat. Leave it out for a call.")
    task: str = Field(min_length=1, description="The question, complete in itself: it knows nothing of this chat.")
    call: Optional[str] = Field(default=None, description="The number of the call it is about, which it then gets.")


class Answer(BaseModel):
    label: str = Field(description="What you found in at most 3 words, such as 'Lost appointment', not 'Yes'.")
    found: str = Field(description="What you found, in at most 3 short sentences.")
    quote: Optional[str] = Field(default=None, description="One line that shows it, copied word for word.")


class CountedAnswer(Answer):
    counts: bool = Field(description="Whether what is counted is so in your case.")


@dataclass
class Job:
    title: str
    task: str
    instructions: str
    prompt: str
    call_id: Optional[str] = None
    number: Optional[int] = None
    read: list[str] = field(default_factory=list)  # its call, or what it looked up: a quote has to be in it


Ask = Callable[[Job, type[Answer]], Awaitable[Answer]]


class Team:
    def __init__(
        self,
        jobs: Sequence[Job],
        *,
        answer: Ask,
        doing: str,
        done: str,
        counts: Optional[str] = None,
        background: bool = False,
        slots: Optional[asyncio.Semaphore] = None,
        on_change: Callable[[dict[str, Any]], None] = lambda fields: None,
        on_end: Callable[[str], Any] = lambda text: None,
    ):
        self.jobs, self.answer, self.doing, self.done = jobs, answer, doing, done
        self.counts, self.background = (counts or "").strip().rstrip("."), background
        self.slots = slots or asyncio.Semaphore(MAX_PARALLEL)
        self.on_change, self.on_end = on_change, on_end
        self.over = False
        self.rows = [
            {
                "id": f"s{i}",
                "title": job.title,
                "call_id": job.call_id,
                "number": job.number,
                "status": "waiting",
                "started_at": None,
                "ended_at": None,
                "asked": job.task,
                "label": None,
                "found": None,
                "quote": None,
                "counts": None,
            }
            for i, job in enumerate(jobs, start=1)
        ]

    async def run(self) -> None:
        self._changed()
        try:
            await asyncio.gather(*(self._one(row, job) for row, job in zip(self.rows, self.jobs)))
        finally:
            for row in self.rows:  # cancelled before it had begun
                if row["status"] in ("waiting", "running"):
                    row.update(status="stopped", ended_at=iso(utcnow()))
            self.over = True
            self._changed()

    async def _one(self, row: dict, job: Job) -> None:
        async with self.slots:
            row.update(status="running", started_at=iso(utcnow()))
            self._changed()
            try:
                shape = CountedAnswer if self.counts else Answer
                said = await asyncio.wait_for(self.answer(job, shape), MAX_SECONDS)
                row.update(
                    status="done",
                    label=_short(said.label),
                    found=said.found.strip(),
                    quote=quoted(said.quote, job.read),
                    counts=getattr(said, "counts", None),
                )
            except asyncio.CancelledError:
                row["status"] = "stopped"
                raise
            except Exception as e:  # the model or the network; the others go on
                logger.warning(f"[subagents] {job.title} broke: {type(e).__name__}: {e}")
                row.update(status="failed", found="Could not be read" if job.call_id else "Did not finish")
            finally:
                row["ended_at"] = iso(utcnow())
        self._changed()
        self.on_end(_line(row))

    def _changed(self) -> None:
        self.on_change(self.item())

    @property
    def finished(self) -> int:
        return sum(r["status"] == "done" for r in self.rows)

    @property
    def ended(self) -> int:
        return sum(r["ended_at"] is not None for r in self.rows)

    def item(self) -> dict[str, Any]:
        """What the chat item shows now."""
        rows = [dict(r) for r in self.rows]
        same = {"background": self.background, "subagents": rows}
        if not self.over:
            return {"status": "running", "title": self.doing, "summary": None, **same}
        status = "ok" if self.finished else "failed"
        return {"status": status, "title": self.headline(), "summary": self.count(), **same}

    def headline(self) -> str:
        """`done`, true also when some did not finish: "Read 7 of 8 calls"."""
        total, missing = len(self.rows), len(self.rows) - self.finished
        if not missing:
            return self.done
        said, found = re.subn(rf"\b{total}\b", f"{self.finished} of {total}", self.done, count=1)
        return said if found else f"{self.done}, {missing} did not finish"

    def count(self) -> Optional[str]:
        """ "2 lost their appointment" """
        if not self.counts or not self.finished:
            return None
        return f"{sum(bool(r['counts']) for r in self.rows) or 'none'} {self.counts}"

    def text(self) -> str:
        head = ", ".join(filter(None, [self.headline(), self.count()]))
        return "\n".join([f"{head}.", *(f"- {_line(r)}" for r in self.rows)])


def _line(row: dict) -> str:
    who = row["title"] + (f" (call {row['number']})" if row["number"] is not None else "")
    if row["status"] != "done":
        return f"{who}: no answer, it {'broke' if row['status'] == 'failed' else 'was stopped'}."
    quote = f' "{row["quote"]}"' if row["quote"] else ""
    return f"{who}: {row['label']}. {row['found']}{quote}"


def _short(label: str) -> str:
    return " ".join(label.split()[:3]).rstrip(".,;:")


def quoted(quote: Optional[str], read: Sequence[str]) -> Optional[str]:
    """The quote without what the transcript puts around a line. None when nothing it read says so."""
    said = re.sub(r"^\s*(\d+\s+)?((agent|caller):\s*)?", "", quote or "").strip().strip("\"'“”‘’").strip()
    if not said:
        return None
    return said if any(_plain(said) in _plain(line) for text in read for line in text.splitlines()) else None


def _plain(text: str) -> str:
    text = text.translate(str.maketrans("“”‘’", "\"\"''"))
    return " ".join(text.split()).casefold()


def looking(tools: Sequence[Tool], job: Job) -> list[Tool]:
    """Its tools: they note what it read, and stop after MAX_TOOL_CALLS, so that it answers with what it has."""
    used = 0

    def noted(tool: Tool) -> Tool:
        @functools.wraps(tool)
        async def call(*args: Any, **kwargs: Any) -> ToolResult:
            nonlocal used
            used += 1
            if used > MAX_TOOL_CALLS:
                return ToolResult("You have no more tool calls. Answer now with what you have.", ok=False)
            result = await tool(*args, **kwargs)
            if job.call_id is None:  # else a quote has to be from its call
                job.read.append(result.text)
            return result

        return call

    return [noted(t) for t in tools]
