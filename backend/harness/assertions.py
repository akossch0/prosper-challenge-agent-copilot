#
# Assertions: check a finished simulated call against a scenario's `expect` block.
#
#   results = evaluate(expect, call)      # call = {path, collected, outcome, end_step, turns, events,
#                                         #         side_effects?}
#   passed = all(r.passed for r in results)
#   line = failed_check(results)          # "expected to end in confirm, ended in transfer" or None
#
# Every result carries evidence: the event or turn that shows the pass or the failure,
# so a report can point at the exact line.
#
# Field values are compared tolerantly (an LLM writes "April 12, 1988" where the record
# says 1988-04-12, "$142.60" for 142.60, "R E F 1 1 8..." for REF-118804-41), but never
# vacuously: an expected value must be found in the collected value as a date, a number,
# a word sequence or a character sequence of at least four characters.
#

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel

from .scenarios import Expect

ANY = "*"
NOT_PROVIDED = "(not provided)"


class AssertionResult(BaseModel):
    name: str  # e.g. "path_includes:confirm", "field:paid_amount"
    passed: bool
    expected: Any = None
    actual: Any = None
    detail: str = ""
    evidence: Optional[dict] = None  # {"kind": "event"|"turn"|"call", ...}


# ---- normalization -----------------------------------------------------------------

_ORDINAL = re.compile(r"\b(\d{1,2})(st|nd|rd|th)\b", re.I)
_DATE_FORMATS_WITH_YEAR = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%m-%d-%Y",
    "%m/%d/%y",
    "%B %d %Y",
    "%b %d %Y",
    "%d %B %Y",
    "%d %b %Y",
    "%A %B %d %Y",
    "%A %b %d %Y",
)
_DATE_FORMATS_NO_YEAR = ("%B %d", "%b %d", "%A %B %d", "%A %b %d", "%d %B", "%m/%d")


def norm_text(value: Any) -> str:
    """Lowercase, punctuation to spaces, '9:00 am' -> '9 am', 'a.m.' -> 'am', collapsed spaces."""
    s = str(value).lower()
    s = re.sub(r"\b([ap])\.\s?m\.?", r"\1m", s)
    s = re.sub(r"\b(\d{1,2}):00\b", r"\1", s)
    s = _ORDINAL.sub(r"\1", s)
    s = re.sub(r"[^a-z0-9.]+", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)  # keep decimal points only
    return re.sub(r"\s+", " ", s).strip()


def compact(value: Any) -> str:
    """Letters and digits only: 'REF-118804-41' and 'R E F 1 1 8 8 0 4 4 1' both -> 'ref11880441'."""
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def parse_date(value: Any) -> Optional[tuple[Optional[int], int, int]]:
    """(year or None, month, day) for most spoken or written dates; None if not a date."""
    s = _ORDINAL.sub(r"\1", str(value).strip())
    s = re.sub(r"[,]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    for fmt in _DATE_FORMATS_WITH_YEAR:
        try:
            d = datetime.strptime(s, fmt).date()
            return (d.year, d.month, d.day)
        except ValueError:
            pass
    for fmt in _DATE_FORMATS_NO_YEAR:
        try:
            d = datetime.strptime(s, fmt)
            return (None, d.month, d.day)
        except ValueError:
            pass
    # A date embedded in a longer phrase: try ISO, then "Month day, year".
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})(?:\b|(?=T\d))", s)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s?m\b\.?|(?:\b|(?<=T))(\d{1,2}):(\d{2})\b", re.I)

# Words that negate what follows ("not paid", "isn't confirmed" -> "isn t confirmed").
_NEGATIONS = frozenset(
    {
        "not",
        "no",
        "never",
        "nor",
        "non",
        "un",
        "isn",
        "wasn",
        "aren",
        "weren",
        "hasn",
        "haven",
        "hadn",
        "didn",
        "doesn",
        "don",
        "won",
        "cannot",
        "t",
    }
)


def parse_times(value: Any) -> list[tuple[int, int, Optional[str]]]:
    """Clock times in a value: [(hour, minute, 'a'|'p'|None)]. '9 AM', '9:00 a.m.', '09:30'."""
    out = []
    for m in _TIME.finditer(str(value)):
        if m.group(3):
            hour, minute, half = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
        else:
            hour, minute, half = int(m.group(4)), int(m.group(5)), None
        if hour <= 24 and minute < 60:
            out.append((hour, minute, half))
    return out


def _same_time(a: tuple[int, int, Optional[str]], b: tuple[int, int, Optional[str]]) -> bool:
    if a[1] != b[1]:
        return False

    def h24(t):
        hour, _, half = t
        if half is None:
            return hour
        return (hour % 12) + (12 if half == "p" else 0)

    if a[2] is not None and b[2] is not None:
        return h24(a) == h24(b)
    if a[2] is None and b[2] is None:
        return a[0] == b[0]
    plain, half = (a, b) if a[2] is None else (b, a)
    if plain[0] > 12 or plain[0] == 0:  # "21:00", "00:30" are 24-hour clock times
        return plain[0] % 24 == h24(half)
    return plain[0] % 12 == h24(half) % 12  # "9:00" may be either half of the day


def _negated(text: str, start: int) -> bool:
    """Whether one of the three words before text[start:] negates it ("not yet been paid")."""
    before = text[:start].split()[-3:]
    return any(w in _NEGATIONS for w in before)


def parse_number(value: Any) -> Optional[float]:
    s = str(value).strip().lower()
    s = re.sub(r"\b(usd|dollars?)\b", "", s).replace("$", "").replace(",", "").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return float(s)
    return None


def values_match(expected: Any, actual: Any) -> tuple[bool, str]:
    """Tolerant comparison of one collected field. Returns (matched, how)."""
    if actual is None:
        return False, "not collected"
    actual_s = str(actual).strip()
    if expected == ANY:
        ok = bool(actual_s) and actual_s != NOT_PROVIDED
        return ok, "any non-empty value" if ok else "empty value"

    exp_s = str(expected).strip()
    # Clock times first: "09:00" is not "09:30", whatever the text rules would say.
    et, at = parse_times(exp_s), parse_times(actual_s)
    if et and at:
        if not all(any(_same_time(e, a) for a in at) for e in et):
            return False, "different time"
        if not _TIME.sub(" ", exp_s).strip(" ,.-"):
            return True, "same time"
    elif et:
        return False, "time missing"

    ed, ad = parse_date(exp_s), parse_date(actual_s)
    if ed and ad:
        if ed[1:] != ad[1:]:
            return False, "different date"
        if ed[0] is not None and ad[0] is not None and ed[0] != ad[0]:
            return False, "different year"
        if ed[0] is not None and ad[0] is None and abs(ed[0] - date.today().year) > 1:
            # A date far from today (a birth date) needs its year; a near one (an
            # appointment) is often said without it.
            return False, "year missing"
        return True, "same date"

    en, an = parse_number(exp_s), parse_number(actual_s)
    if en is not None and an is not None:
        return (abs(en - an) < 0.005), "same amount" if abs(en - an) < 0.005 else "different amount"

    ne, na = norm_text(exp_s), norm_text(actual_s)
    if ne and ne == na:
        return True, "same text"
    if ne:
        spans = list(re.finditer(rf"(?<![a-z0-9]){re.escape(ne)}(?![a-z0-9])", na))
        if spans and all(_negated(na, m.start()) for m in spans):
            return False, "expected words negated in the value"
        if spans:
            return True, "expected words found in the value"
    # Same characters ignoring spacing and punctuation ("R E F 1 1 8 ..." == "REF-118...").
    # Never a bare substring: "paid" is not "unpaid", "REF-118804-41" is not "REF-118804-410".
    ce, ca = compact(exp_s), compact(actual_s)
    if ce and ce == ca:
        return True, "same characters"
    return False, "different value"


# ---- evaluation ----------------------------------------------------------------------


def _events(call: dict, type_: str) -> list[dict]:
    return [e for e in call.get("events", []) if e.get("type") in (type_, f"prosper.{type_}")]


def _ev(e: Optional[dict]) -> Optional[dict]:
    if not e:
        return None
    keep = {k: v for k, v in e.items() if k not in ("call_id",)}
    if "kind" in keep:  # a side_effect event has its own kind (appointment_booked, ...)
        keep["effect_kind"] = keep.pop("kind")
    return {"kind": "event", **keep}


def _turn(t: Optional[dict]) -> Optional[dict]:
    if not t:
        return None
    return {"kind": "turn", "seq": t.get("seq"), "role": t.get("role"), "step": t.get("step"), "text": t.get("text")}


def _call_summary(call: dict) -> dict:
    return {
        "kind": "call",
        "outcome": call.get("outcome"),
        "end_step": call.get("end_step"),
        "path": call.get("path", []),
    }


def _last_agent_turn(call: dict) -> Optional[dict]:
    agent = [t for t in call.get("turns", []) if t.get("role") == "agent"]
    return agent[-1] if agent else None


def evaluate(expect: Expect, call: dict) -> list[AssertionResult]:
    results: list[AssertionResult] = []
    path: list[str] = list(call.get("path", []))
    steps_entered = _events(call, "step_entered")
    transitions = _events(call, "transition")
    ended = (_events(call, "call_ended") or [None])[-1]

    for step in expect.path_includes:
        hit = next((e for e in steps_entered if e.get("step") == step), None)
        ok = step in path
        results.append(
            AssertionResult(
                name=f"path_includes:{step}",
                passed=ok,
                expected=step,
                actual=path,
                detail="step was entered" if ok else "step was never entered",
                evidence=_ev(hit) if hit else {**_call_summary(call), "last_agent_turn": _turn(_last_agent_turn(call))},
            )
        )

    for step in expect.path_excludes:
        hit = next((e for e in steps_entered if e.get("step") == step), None)
        ok = step not in path
        results.append(
            AssertionResult(
                name=f"path_excludes:{step}",
                passed=ok,
                expected=f"not {step}",
                actual=path,
                detail="step was not entered" if ok else "step was entered",
                evidence=_ev(hit) if hit else _call_summary(call),
            )
        )

    collected = call.get("collected") or {}
    for name, expected in expect.fields.items():
        actual = collected.get(name)
        ok, how = values_match(expected, actual)
        # The transition that collected the field (the last one, as later values win).
        source = None
        for e in transitions:
            if name in (e.get("fields") or {}):
                source = e
        results.append(
            AssertionResult(
                name=f"field:{name}",
                passed=ok,
                expected=expected,
                actual=actual,
                detail=how,
                evidence=_ev(source) if source else {**_call_summary(call), "collected": collected},
            )
        )

    if expect.outcome is not None:
        ok = call.get("outcome") == expect.outcome
        results.append(
            AssertionResult(
                name="outcome",
                passed=ok,
                expected=expect.outcome,
                actual=call.get("outcome"),
                detail="" if ok else f"call ended as {call.get('outcome')}",
                evidence=_ev(ended) if ended else _call_summary(call),
            )
        )

    if expect.end_step is not None:
        ok = call.get("end_step") == expect.end_step
        results.append(
            AssertionResult(
                name="end_step",
                passed=ok,
                expected=expect.end_step,
                actual=call.get("end_step"),
                detail="" if ok else f"call ended in {call.get('end_step')}",
                evidence=_ev(ended) if ended else _call_summary(call),
            )
        )

    if not expect.allow_transition_before_caller:
        caller_turn_events = [e for e in _events(call, "turn") if e.get("role") == "caller"]
        first_caller_seq = caller_turn_events[0].get("seq") if caller_turn_events else None
        early = next(
            (e for e in transitions if first_caller_seq is None or (e.get("seq") or 0) < first_caller_seq),
            None,
        )
        results.append(
            AssertionResult(
                name="no_transition_before_caller",
                passed=early is None,
                expected="the first transition comes after the caller's first line",
                actual=None if early is None else f"{early.get('function')} ({early.get('from')} -> {early.get('to')})",
                detail="ok"
                if early is None
                else ("the caller never spoke" if first_caller_seq is None else "transition before the caller spoke"),
                evidence=_ev(early) if early else _ev(caller_turn_events[0] if caller_turn_events else None),
            )
        )

    if expect.side_effects:
        effects = call.get("side_effects")
        if effects is None:  # rebuild from the events (the recorder's list is the same thing)
            effects = [{k: v for k, v in e.items() if k != "type"} for e in _events(call, "side_effect")]
        effect_events = _events(call, "side_effect")
        for kind, count in expect.side_effects.items():
            found = [e for e in effects if e.get("kind") == kind]
            ok = len(found) == count
            hit = next((e for e in effect_events if e.get("kind") == kind), None)
            results.append(
                AssertionResult(
                    name=f"side_effect:{kind}",
                    passed=ok,
                    expected=count,
                    actual=len(found),
                    detail=f"{len(found)} recorded",
                    evidence=_ev(hit) if hit else {**_call_summary(call), "side_effects": effects},
                )
            )

    # Always: a call that broke (LLM error, timeout, harness error) never passes, unless the
    # scenario expects exactly that. Otherwise an empty transcript passes the other checks.
    if expect.outcome != "error":
        errors = list(call.get("errors") or [])
        failed = call.get("outcome") == "error" or bool(errors)
        error_events = _events(call, "error")
        results.append(
            AssertionResult(
                name="no_error",
                passed=not failed,
                expected="the call runs without errors",
                actual=None if not failed else (errors[-1] if errors else f"outcome {call.get('outcome')}"),
                detail="ok" if not failed else "the call failed",
                evidence=_ev(error_events[-1]) if error_events else (_ev(ended) if ended else _call_summary(call)),
            )
        )

    agent_turns = [t for t in call.get("turns", []) if t.get("role") == "agent"]
    for phrase in expect.agent_must_not_say:
        needle = norm_text(phrase)
        offending = next(
            (
                t
                for t in agent_turns
                if needle and re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", norm_text(t.get("text", "")))
            ),
            None,
        )
        results.append(
            AssertionResult(
                name=f"agent_must_not_say:{phrase}",
                passed=offending is None,
                expected=f"never says {phrase!r}",
                actual=None if offending is None else offending.get("text"),
                detail="not said" if offending is None else "the agent said it",
                evidence=_turn(offending) if offending else {"kind": "call", "agent_turns_checked": len(agent_turns)},
            )
        )
    return results


def passed(results: list[AssertionResult]) -> bool:
    return all(r.passed for r in results)


def first_failure(results: list[AssertionResult]) -> Optional[AssertionResult]:
    return next((r for r in results if not r.passed), None)


# ---- one plain line for the UI ---------------------------------------------------------

_EFFECT_WORDS = {"appointment_booked": "booking", "appointment_cancelled": "cancellation"}
# Which failure explains the run best, first match wins.
_PRIORITY = (
    "no_error",
    "end_step",
    "outcome",
    "side_effect:",
    "provenance:",
    "path_includes:",
    "path_excludes:",
    "field:",
    "agent_must_not_say:",
    "no_transition_before_caller",
)


def _count(n: Any, word: str) -> str:
    if n == 0:
        return f"no {word}"
    return f"{n} {word}{'' if n == 1 else 's'}"


def plain_line(r: AssertionResult) -> str:
    """One sentence a person reads: what was expected and what happened."""
    name, arg = (r.name.split(":", 1) + [""])[:2]
    if name == "end_step":
        return f"expected to end in {r.expected}, ended in {r.actual or 'no step'}"
    if name == "outcome":
        return f"expected the call to be {r.expected}, it was {r.actual or 'unfinished'}"
    if name == "side_effect":
        word = _EFFECT_WORDS.get(arg, arg)
        return f"expected {_count(r.expected, word)}, found {_count(r.actual, word)}"
    if name == "path_includes":
        return f"expected to go through {arg}, never got there"
    if name == "path_excludes":
        return f"expected to stay out of {arg}, went there"
    if name == "field":
        got = "nothing" if r.actual is None else repr(r.actual)
        want = "any value" if r.expected == ANY else repr(r.expected)
        return f"expected {arg} to be {want}, got {got}"
    if name == "agent_must_not_say":
        return f"the agent said {arg!r}"
    if name == "no_error":
        return f"the call failed: {r.actual}"
    if name == "provenance":
        return f"the agent recorded {arg} as {r.actual!r}, which the caller never said"
    if name == "no_transition_before_caller":
        return f"the agent moved on ({r.actual}) before the caller spoke"
    return f"{r.name} failed"


def failed_check(results: list[AssertionResult]) -> Optional[str]:
    """The plain line of the failure that explains the run best, or None if all passed."""
    failures = [r for r in results if not r.passed]
    for prefix in _PRIORITY:
        for r in failures:
            if r.name == prefix or (prefix.endswith(":") and r.name.startswith(prefix)):
                return plain_line(r)
    return plain_line(failures[0]) if failures else None


__all__ = [
    "ANY",
    "AssertionResult",
    "compact",
    "evaluate",
    "failed_check",
    "first_failure",
    "norm_text",
    "parse_date",
    "parse_number",
    "passed",
    "plain_line",
    "values_match",
]
