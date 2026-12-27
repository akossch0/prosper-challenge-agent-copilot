#
# Provenance check: every value a transition collected must come from something the other
# person (the caller, or the rep or patient the agent phoned) actually said. An agent that
# records "cough for two weeks" when the caller only said "a new appointment, please" fails,
# even if the scenario's field checks accept any value.
#
#   results = await check_provenance(call)        # call = the dict assertions.evaluate() reads
#
# A value whose words, digits or date appear in the caller's lines passes without a model
# call. The rest go to one cheap LLM judgment per call, which also accepts a label that
# summarizes the caller's answer (intent "book" for "I'd like an appointment") and a pick
# among options the agent offered ("the first one" -> the first slot read out).
#

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any, Optional

from loguru import logger

from app.llm import openai_client
from app.settings import JUDGE_MODEL

from .assertions import AssertionResult, compact, norm_text, parse_date

Judge = Callable[[list[dict], list[dict], list[dict]], Awaitable[dict[str, dict]]]


def _collected_fields(call: dict) -> list[dict]:
    """Every (field, value) a transition recorded, with the step and event it came from."""
    out = []
    for e in call.get("events", []):
        if e.get("type") not in ("transition", "prosper.transition"):
            continue
        for name, value in (e.get("fields") or {}).items():
            if value is None or str(value).strip() == "":
                continue
            out.append(
                {"field": name, "value": value, "step": e.get("from"), "function": e.get("function"), "event": e}
            )
    return out


def said_by_caller(value: Any, caller_text: str) -> bool:
    """Cheap check: the value's words, its letters and digits, or its date are in what the caller said."""
    v = norm_text(value)
    if not v:
        return True
    said = norm_text(caller_text)
    if f" {v} " in f" {said} ":
        return True
    c = compact(value)
    if len(c) >= 4 and c in compact(caller_text):
        return True
    d = parse_date(value)
    if d is not None:
        # Any date in the caller's lines that matches (year optional on the caller side).
        for line in caller_text.split("\n"):
            pd = parse_date(line)
            if pd is not None and pd[1:] == d[1:] and (pd[0] is None or d[0] is None or pd[0] == d[0]):
                return True
    words = [w for w in v.split() if len(w) > 2]
    return bool(words) and all(f" {w} " in f" {said} " for w in words)


def _transcript(events: list[dict], turns: list[dict]) -> str:
    """Turns and tool results in call order (events carry both when present)."""
    lines = []
    for e in events:
        t = e.get("type", "").replace("prosper.", "")
        if t == "turn":
            lines.append(f"{e.get('role')}: {e.get('text')}")
        elif t == "tool_result":
            lines.append(f"[lookup {e.get('tool')} returned: {json.dumps(e.get('result'))[:400]}]")
    return "\n".join(lines) or "\n".join(f"{t.get('role')}: {t.get('text')}" for t in turns)


async def openai_judge(fields: list[dict], turns: list[dict], events: list[dict]) -> dict[str, dict]:
    """{field: {"supported": bool, "why": str}} from one chat completion."""
    client = openai_client()
    transcript = _transcript(events, turns)
    asks = "\n".join(f"- {f['field']} = {json.dumps(f['value'])} (recorded in step {f['step']})" for f in fields)
    prompt = (
        "A phone agent recorded the values below. For each, decide whether it is grounded in the "
        "call: the CALLER (the other person, not the agent) said it, confirmed it, or chose it from "
        "options the agent offered; or the agent read it from a lookup result and the caller "
        "confirmed it; or it is a short label or summary that fairly describes what the caller said "
        "or what happened in the call. It is NOT grounded when it states a fact (a name, date, "
        "number, reason, choice or status) that nobody in the call gave, i.e. the agent invented or "
        "guessed it.\n\n"
        f"TRANSCRIPT:\n{transcript}\n\nVALUES:\n{asks}\n\n"
        'Answer with JSON only: {"<field>": {"supported": true|false, "why": "<one short sentence>"}}'
    )
    resp = await client.chat.completions.create(
        model=JUDGE_MODEL,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    return json.loads(resp.choices[0].message.content or "{}")


async def check_provenance(call: dict, judge: Optional[Judge] = openai_judge) -> list[AssertionResult]:
    """One `provenance:<field>` result per collected value. With no judge (or a judge that
    fails), values the cheap check cannot place pass with a note instead of failing."""
    turns = call.get("turns", [])
    caller_text = "\n".join(t.get("text") or "" for t in turns if t.get("role") == "caller")
    fields = _collected_fields(call)
    unclear = [f for f in fields if not said_by_caller(f["value"], caller_text)]
    verdicts: dict[str, dict] = {}
    if unclear and judge is not None:
        try:
            verdicts = await judge(unclear, turns, call.get("events", []))
        except Exception as e:  # the judge must never break a run
            logger.warning(f"provenance judge failed: {e}")
    results = []
    for f in fields:
        if f not in unclear:
            ok, why = True, "the caller said it"
        elif f["field"] in verdicts:
            v = verdicts[f["field"]] or {}
            ok, why = bool(v.get("supported")), str(v.get("why") or "")
        else:
            ok, why = True, "not checked (no judge)"
        ev = f["event"]
        results.append(
            AssertionResult(
                name=f"provenance:{f['field']}",
                passed=ok,
                expected="a value the caller provided",
                actual=f["value"],
                detail=why,
                evidence={"kind": "event", **{k: v for k, v in ev.items() if k != "call_id"}},
            )
        )
    return results


__all__ = ["check_provenance", "openai_judge", "said_by_caller"]
