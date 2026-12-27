#
# Whether a test caller's call went well: "Test with calls" (gate.py), the copilot's `simulate` (tools.py) and the
# Test tab (callers.py) all ask here.
#
#   found = await judge_call(call_id, spec, config, rules)     # reads the call if nobody has, and keeps the result
#   found = verdict(call, load_trace(s, call.id), spec, config, rules)     # from what is kept, at once
#   groups = await same(["Asked twice.", "Asked again for the name."], spent)     # [[0, 1]]
#
# Code checks first (`judge` in harness/seeds.py). Then one model reads the call and says what went wrong, and a second
# one has to confirm everything serious. They see the call, the agent and what the caller wanted: not that there was a
# change, nor what code found. What they say is kept in the call's meta, so a call is read once. A reader that breaks
# or is slow costs nothing but itself.
#

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Optional
from weakref import WeakKeyDictionary

from loguru import logger
from pydantic import BaseModel, Field

from agent_builder.edit_rows import plain_name, plain_names
from agent_builder.rules import check_trace
from agent_builder.schema import AgentConfig, Rule
from app import costs, store, trace
from app.db import session_scope
from app.models import Call
from app.settings import SUBAGENT_MODEL, readers_enabled
from harness.seeds import SeedSpec, judge

from .pydantic_runtime import PydanticRuntime
from .runtime import Runtime, Usage
from .texts import agent_text, transcript

MAX_SECONDS = 30.0  # for one call, both readers
MAX_PARALLEL = 8

_runtime: Runtime = PydanticRuntime()
_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()

READ = """\
You read one test call of a clinic's phone agent and say what went wrong in it, if anything.
Report only what a clinic manager would want fixed: the caller did not get what they asked for or was left with a wrong \
result; the agent said something its tools did not confirm; it asked again for something already given and understood; it \
overlooked part of a request; it broke a guideline; it cut the call off.
Do not report style, small wording, a caller's own mistake, or asking once more after a failed lookup or unclear answer. \
A tool that found nothing is not a problem if the agent dealt with it. Most calls are fine: then the list is empty. One \
entry per problem, the clearest line."""

CONFIRM = """\
Another reader claims these things went wrong in a call of a clinic's phone agent. Check each claim against the call and \
the agent's steps. A claim fails when the lines don't show it, when the agent did what its steps and guidelines say, when \
the caller caused it, or when the caller got what they needed all the same. One verdict per claim, in order."""

SAME = """\
These problems were found in calls of a clinic's phone agent, by different people in their own words. Say which lines are \
about the same problem: the same thing went wrong for the caller, also when one names the cause and another the result. \
What went wrong in another way stays apart."""


class Oddity(BaseModel):
    line: int = Field(description="Number at the start of the line that shows it.")
    serious: bool = Field(
        description="True: the caller ended without what they asked for or with a wrong result, was told something "
        "untrue, or a guideline was broken. False: only clumsy, such as asking for something twice."
    )
    what: str = Field(description="What went wrong, for the clinic, in at most 12 plain words.")


class Reading(BaseModel):
    problems: list[Oddity] = Field(description="Empty when the call went as it should.")


class Verdict(BaseModel):
    why: str = Field(description="What the call shows, in one sentence, with line numbers.")
    holds: bool = Field(description="True only if the lines show it and the caller was really worse off or misled.")


class Verdicts(BaseModel):
    verdicts: list[Verdict]


class Groups(BaseModel):
    groups: list[list[int]] = Field(description="The numbers of the lines about one problem. Leave out single ones.")


@dataclass
class Judged:
    passed: bool
    problems: list[dict]  # {"text", "at"}
    remarks: list[dict]
    read: bool
    # What tells a problem from others without a model: the words of the check in code, or its own. One per problem.
    failed_checks: list[str] = field(default_factory=list)
    cost_usd: Optional[float] = 0.0  # what reading it cost just now

    def shown(self) -> dict[str, Any]:
        return {"passed": self.passed, "problems": self.problems, "remarks": self.remarks, "read": self.read}


async def judge_call(call_id: str, spec: SeedSpec, config: AgentConfig, rules: list[Rule]) -> Judged:
    """`config` is the agent the call ran on; `rules` may come from a later draft. The database is not held while a
    model reads."""
    spent: list[Usage] = []
    with session_scope() as s:
        call = store.get_call(s, call_id)
        t = trace.load_trace(s, call_id)
    reading = None
    if to_read(call):
        failed = judge(spec, config, rules, t)
        reading = await _read(call, t, spec, config, [sentence(f, config) for f in failed], spent)
        for p in reading["problems"] if reading else []:
            p["checks"] = [failed[i] for i in p["checks"]]
    with session_scope() as s:
        call = store.get_call(s, call_id)
        if reading:
            call.meta = {**(call.meta or {}), "reading": reading}
        found = verdict(call, t, spec, config, rules)
        call.meta = {**(call.meta or {}), "judged": found.shown()}
        s.add(call)
    found.cost_usd = price(spent)
    return found


def to_read(call: Call) -> bool:
    """Whether a model still has to read it. One that broke says nothing about the agent."""
    return readers_enabled() and call.outcome != "error" and "reading" not in (call.meta or {})


def verdict(call: Call, t: dict, spec: SeedSpec, config: AgentConfig, rules: list[Rule]) -> Judged:
    """What code finds in it now, and what the readers said when they read it."""
    reading = (call.meta or {}).get("reading") if readers_enabled() else None
    failed = judge(spec, config, rules, t)
    problems, keys, told = [], [], set()
    for p in (reading or {}).get("problems", []):
        both = [f for f in p["checks"] if f in failed]
        at = p["at"] if p["at"] is not None or not both else _at(both[0], spec, config, rules, t)
        problems.append({"text": p["text"], "at": at})
        keys.append(both[0] if both else p["text"])
        told |= set(both)
    for f in failed:
        if f not in told:
            problems.append({"text": sentence(f, config), "at": _at(f, spec, config, rules, t)})
            keys.append(f)
    remarks = list(reading["remarks"]) if reading else []
    return Judged(not problems, problems, remarks, reading is not None, keys)


def price(spent: Sequence[Usage]) -> Optional[float]:
    tokens = ("input_tokens", "cached_tokens", "output_tokens", "written_tokens")
    return costs.cost_usd(SUBAGENT_MODEL, **{k: sum(getattr(u, k) for u in spent) for k in tokens})


# ---- the readers ---------------------------------------------------------------------------------


async def _read(
    call: Call, t: dict, spec: SeedSpec, config: AgentConfig, failed: list[str], spent: list[Usage]
) -> Optional[dict]:
    """{"problems": [{"text", "at", "checks"}], "remarks"}: `checks` are those of `failed`, by position, that say the
    same. None when a reader broke or took too long."""
    slots = _slots.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(MAX_PARALLEL))
    async with slots:
        try:
            return await asyncio.wait_for(_two_readers(call, t, spec, config, failed, spent), MAX_SECONDS)
        except Exception as e:  # code decides alone
            logger.warning(f"[readers] {call.id} could not be read: {type(e).__name__}: {e}")
            return None


async def _two_readers(call, t, spec, config, failed, spent) -> dict:
    agent = agent_text(config)
    text = f"WHAT THE CALLER WANTED\n{spec.goal}\n\nTHE CALL\n{transcript(call, t)}"
    reading = await _ask(f"{READ}\n\n{agent}", text, Reading, spent)
    claims = [p for p in reading.problems if p.serious]
    if claims:
        listed = "\n".join(f"- line {p.line}: {p.what}" for p in claims)
        answer = await _ask(f"{CONFIRM}\n\n{agent}", f"{text}\n\nCLAIMS\n{listed}", Verdicts, spent)
        claims = [p for p, v in zip(claims, answer.verdicts) if v.holds]
    lines = {e["seq"] for e in t["events"]}

    def noted(p: Oddity) -> dict:
        return {"text": plain_names(one_line(p.what)), "at": p.line if p.line in lines else None}

    problems = [{**noted(p), "checks": []} for p in claims]
    if problems and failed:
        problems = await _joined(problems, failed, spent)
    return {"problems": problems, "remarks": [noted(p) for p in reading.problems if not p.serious]}


async def _joined(problems: list[dict], failed: list[str], spent: list[Usage]) -> list[dict]:
    """The readers' problems, each once, with the checks in code that found the same."""
    kept = list(problems)
    for group in await same([*failed, *(p["text"] for p in problems)], spent):
        own = [i for i in group if i < len(failed)]
        theirs = [problems[i - len(failed)] for i in group if i >= len(failed)]
        if own and theirs:
            theirs[0]["checks"] = own
            for p in theirs[1:]:
                kept.remove(p)
    return kept


async def same(texts: list[str], spent: list[Usage]) -> list[list[int]]:
    """The texts about one problem, by position. A text is in one group at most. Nothing when the model breaks."""
    try:
        listed = "\n".join(f"{i}. {text}" for i, text in enumerate(texts, start=1))
        groups = (await asyncio.wait_for(_ask(SAME, listed, Groups, spent), MAX_SECONDS)).groups
    except Exception as e:  # equal sentences are the same problem, and nothing else is
        logger.warning(f"[readers] could not compare: {type(e).__name__}: {e}")
        return []
    out, taken = [], set()
    for group in groups:
        fresh = [i - 1 for i in dict.fromkeys(group) if 1 <= i <= len(texts) and i - 1 not in taken]
        taken |= set(fresh)
        out += [sorted(fresh)] if len(fresh) > 1 else []
    return out


async def _ask(instructions: str, prompt: str, shape: type[BaseModel], spent: list[Usage]) -> Any:
    answer, _ = await _runtime.answer(SUBAGENT_MODEL, instructions, prompt, shape, effort="low", spent=spent)
    return answer


# ---- the checks in code, in plain words ------------------------------------------------------------


def one_line(text: str) -> str:
    """Without the full stop when it is a single sentence, as a row shows it."""
    text = " ".join(text.split())
    return text[:-1] if text.endswith(".") and not re.search(r"[.!?] ", text) else text


def sentence(failed: str, config: AgentConfig) -> str:
    """What `judge` says, for the person who reads the card."""
    if failed.startswith("the call broke:"):
        return "The call broke off"
    if m := re.match(r"broke the rule '(.*)'$", failed, re.S):
        return f"Broke the guideline: {one_line(m[1])}"
    if m := re.match(r"(\d+) appointments were (\w+), expected (\d+)$", failed):
        n, done, expected = int(m[1]), m[2], int(m[3])
        if n == 0:
            return f"No appointment was {done}"
        return f"{n} appointment{' was' if n == 1 else 's were'} {done}, expected {expected or 'none'}"
    names = "|".join(sorted((re.escape(n.name) for n in config.nodes), key=len, reverse=True))
    if names and re.match(r"ended in|the caller hung up|was still going|stopped in", failed):
        failed = re.sub(rf"\b(in|or) ({names})\b", lambda m: f"{m[1]} {plain_name(m[2])}", failed)
    failed = plain_names(failed)
    return failed[:1].upper() + failed[1:]


def _at(failed: str, spec: SeedSpec, config: AgentConfig, rules: list[Rule], t: dict) -> Optional[int]:
    """The event that shows it. None when it is about something that never happened."""
    events = t["events"]

    def last(kind: str, fits=lambda e: True) -> Optional[int]:
        return next((e["seq"] for e in reversed(events) if e["type"] == f"prosper.{kind}" and fits(e)), None)

    if failed.startswith("the call broke:"):
        return last("error")
    if failed.startswith("broke the rule "):
        ended = {"outcome": t["outcome"], "end_step": t["end_step"]}
        broken = (r for r in rules if failed == f"broke the rule '{r.text}'")
        found = (check_trace(r, events, config, ended) for r in broken)
        return next((f.seq for f in found if f.status == "violated"), None)
    if m := re.match(r"[1-9]\d* appointments were (\w+)", failed):
        return last("side_effect", lambda e: e.get("kind") == f"appointment_{m[1]}")
    if failed.startswith("the agent said "):
        said = [p for p in spec.expect.never_said if repr(p) in failed]
        return last("turn", lambda e: e["role"] == "agent" and any(p.lower() in e["text"].lower() for p in said))
    if failed.startswith(("ended in ", "the caller hung up", "was still going", "stopped in ")):
        return last("step_entered")
    return None
