#
# What a change's card says about its checks, problems first: a few words with a count beside them (`value`), or a
# plain sentence with more under it (`detail`).
#
#   rows(shown)      # `shown` is the proposal as proposals.as_dict makes it
#
# States: problem (the change causes it), risk, ok or running (test calls), holds (on every path), untested, old
# (it happened before the change too). Counts and verdicts come from gate.py, sentences from judging.py.
#

from __future__ import annotations

from typing import Optional

from agent_builder.edit_rows import plain_names

from .judging import one_line

BAD = ("still_fails", "regressed", "fails")
NOT_MADE = "the call could not be made"


def rows(shown: dict, *, first_draft: bool = False) -> list[dict]:
    """`first_draft`: the agent had no steps before, so nobody is `still` fine."""
    gate = shown["gate"]
    if gate is None:  # still being built
        return []
    tested = _tested(gate, first_draft)
    failing = [r["text"] for r in gate["reasons"] if r["from"] == "graph"]
    out = [_row(f"clash:{i}", "problem", c["text"]) for i, c in enumerate(shown["clashes"])]
    out += [_row(f"graph:{i}", "problem", text) for i, text in enumerate(failing)]
    out += [r for r in tested if r["state"] == "problem"]
    out += [r for r in tested if r["state"] in ("ok", "running")]
    if _untested(shown):
        out.append(
            _row("untested", "untested", f"Not tested with calls{'' if shown['state'] == 'applied' else ' yet'}")
        )
    out += _guidelines(gate["rules"], first_draft, failed=bool(failing))
    out += _risks(shown) + [r for r in tested if r["state"] == "risk"]
    return out + [r for r in tested if r["state"] == "old"]


def _row(id_: str, state: str, text: str, detail: Optional[str] = None, **more) -> dict:
    """`ask`: what to ask for when it has to be fixed, where the row itself is too short to say it."""
    text, detail = one_line(plain_names(text)), detail and plain_names(detail)
    return {"id": id_, "state": state, "text": text, "value": None, "detail": detail, "calls": [], "ask": [], **more}


def _risks(shown: dict) -> list[dict]:
    out = [_row("risk", "risk", shown["trade_off"])] if shown["trade_off"] else []
    for caller in shown["broken_callers"]:
        text = f"'{caller['name']}' expects to end in a step that this removes"
        out.append(_row(f"removed:{caller['id']}", "risk", text))
    gate = shown["gate"]
    if gate["calls_on_older_draft"]:
        out.append(_row("older", "risk", "The agent was edited after these calls"))
    if gate["calls"] == "stopped" and _runs(gate):
        text = "The test calls were stopped before they were done"
        out.append(_row("stopped", "risk", text, calls=_calls([x for x in gate["seeds"] if x["after"]])))
    if gate["calls"] == "error":
        out.append(_row("broken", "risk", "The test calls broke off"))
    return out


def _guidelines(rules: list[dict], first_draft: bool, *, failed: bool) -> list[dict]:
    """Which guidelines no path through the graph can break. `failed`: the check says itself what is wrong."""
    now = {status: _lines(rules, "after", status) for status in ("enforced", "not_enforced")}
    broken = now["not_enforced"]
    out = []
    new = [r for r in rules if r["target"] and not failed and _status(r, "after") == "not_enforced"]
    for rule in new:  # a guideline alone: the agent itself stays as it is
        ask = [f"The agent can still break this guideline: {rule['text']}"]
        out.append(_row(f"today:{rule['rule_id']}", "problem", "The agent breaks it today", ask=ask))
    held = now["enforced"] - broken
    if failed or not held:
        return out
    if first_draft:
        text = "Breaks no guideline" if not broken else f"Breaks {len(broken)} of {len(held | broken)} guidelines"
        value = f"{len(held)} checked in code" if not broken else None
        return [*out, _row("holds", "risk" if broken else "holds", text, value=value)]
    closed = _lines(rules, "before", "not_enforced") & held
    if closed:
        texts = dict.fromkeys(r["text"] for r in rules if _line(r) in closed and _status(r, "before") == "not_enforced")
        out.append(_row("closed", "holds", "No path can break this any more", detail="\n".join(texts)))
    return [*out, _row("holds", "holds", "Breaks no guideline it kept before" if broken else "Breaks no guideline")]


def _lines(rules: list[dict], side: str, status: str) -> set[str]:
    """Counted by guideline, as people see them: one can have several checks."""
    return {_line(r) for r in rules if _status(r, side) == status}


def _line(rule: dict) -> str:
    return rule.get("guideline_id") or rule["rule_id"]


def _status(rule: dict, side: str) -> Optional[str]:
    return rule[side] and rule[side]["status"]


def _runs(gate: dict) -> int:
    return sum(x["after"]["runs"] for x in gate["seeds"] if x["after"])


def _untested(shown: dict) -> bool:
    if shown["state"] == "applied":
        return "calls_not_run" in (shown["record"] or {}).get("accepted", [])
    calls = shown["gate"]["calls"]
    return calls == "not_run" and bool(shown["estimate"]) or calls == "stopped" and not _runs(shown["gate"])


# ---- the test calls --------------------------------------------------------------------------------


def _tested(gate: dict, first_draft: bool) -> list[dict]:
    going = gate["calls"] == "running"
    seeds = [x for x in gate["seeds"] if x["after"]]
    stuck = [x for x in seeds if x["target"] and x["verdict"] == "not_reached"]
    targets = [x for x in seeds if x["target"] and x not in stuck]
    others = [x for x in seeds if not x["target"]]
    found = [] if going else [*_target_problems(targets), *_problems([x for x in seeds if x not in targets])]
    if stuck and not targets:
        for x in stuck:
            text = f"'{x['name']}' never got to what changed, so no call shows that it helps"
            found.insert(0, _row(f"stuck:{x['seed_id']}", "problem", text, calls=_calls([x])))
    # Only calls that went wrong before can show that it fixes something.
    before = _sum(targets, "before", "runs"), _sum(targets, "before", "passed")
    fixes = any(x["before"] for x in targets) if going else before[1] < before[0]
    if targets and going:
        text = "Does it fix the problem?" if fixes else "Does it work for the callers it is for?"
        found.append(_row("aim", "running", text, value=_done(targets), calls=_calls(targets)))
    started = [x for x in targets if x["after"]["runs"]]
    if not going and started and all(_good(x) for x in started):
        value = _made(_sum(targets, "after", "passed"), _sum(targets, "after", "runs"))
        value += f", was {before[1]} of {before[0]}" if before[0] else ""
        text = "Fixes the problem" if fixes else "Works for the callers it is for"
        found.append(_row("aim", "ok", text, value=value, calls=_calls(targets)))
    well = [x for x in others if x["after"]["runs"] and _good(x)]
    who = "callers" if first_draft else "other callers still"
    if others and going:
        found.append(_row("others", "running", f"Are {who} fine?", value=_done(others), calls=_calls(others)))
    elif well:
        value = f"{len(well)} of {len(others)}"
        found.append(_row("others", "ok", f"{who[0].upper()}{who[1:]} fine", value=value, calls=_calls(well)))
    return found


def _target_problems(targets: list[dict]) -> list[dict]:
    """What went wrong for the callers it is for, as one result with a sentence for each thing."""
    found = _problems(targets)
    bad = [r for r in found if r["state"] == "problem"]
    if not bad:
        return found
    was = _sum(targets, "before", "runs") - _sum(targets, "before", "passed")
    said = list(dict.fromkeys(r["text"] for r in bad))
    row = _row(
        "aim",
        "problem",
        "Doesn't fix it yet" if was else "Doesn't work yet for the callers it is for",
        "\n".join(said),
        value=_made(_sum(targets, "after", "passed"), _sum(targets, "after", "runs")),
        calls=[c for r in bad for c in r["calls"]],
        ask=said,
    )
    row["calls"] = list({c["call_id"]: c for c in reversed(row["calls"])}.values())[::-1]
    return [row, *(r for r in found if r["state"] != "problem")]


def _good(x: dict) -> bool:
    return x["after"]["passed"] == x["after"]["runs"]


def _made(n: int, of: int) -> str:
    return f"{n} of {of} call{'' if of == 1 else 's'}"


def _sum(seeds: list[dict], side: str, key: str) -> int:
    return sum(x[side][key] for x in seeds if x[side])


def _done(seeds: list[dict]) -> str | None:
    planned = sum(max(x["after"].get("planned", 0), x["after"]["runs"]) for x in seeds)
    return f"{_sum(seeds, 'after', 'runs')} of {planned} done" if planned else None


def _calls(seeds: list[dict], keys: frozenset[str] = frozenset()) -> list[dict]:
    """The calls behind a row, the clearest first: those on the change that show the problem, with its line."""
    out = []
    for side in ("after", "before"):
        for x in (x for x in seeds if x[side]):
            for call in x[side].get("calls") or []:
                shows = [p for k, p in _said(call) if k in keys]
                at = next((p["at"] for p in shows if p["at"] is not None), None)
                one = {"call_id": call["call_id"], "side": side, "passed": call["passed"], "at": at}
                out.append(((side == "before", not shows, at is None), one))
    return [one for _, one in sorted(out, key=lambda x: x[0])]


def _said(call: dict) -> list[tuple[str, dict]]:
    """What went wrong in a call: how it is told from others, and its sentence. A call without
    sentences has only the words of the checks."""
    keys = call["failed_checks"]
    return list(zip(keys, call.get("problems") or [{"text": _capital(k), "at": None} for k in keys]))


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _problems(seeds: list[dict]) -> list[dict]:
    """A row for each thing that went wrong with the change, over the callers it happened to."""
    merged: dict[tuple[str, str], list] = {}
    for x in seeds:
        first, mine = one_of(x), []
        for key in dict.fromkeys(first.get(k, k) for k in x["after"]["failed_checks"]):
            keys = frozenset(k for k in [key, *first] if first.get(k, k) == key)
            now, was = _count(x["after"], keys), _count(x["before"], keys)
            mine.append((_state(x, now, was), key, (x, keys, now, was)))
        worse = x["verdict"] in BAD and all(state != "problem" for state, *_ in mine)
        for state, key, one in mine:  # each as often as before, and still more calls went wrong
            merged.setdefault(("problem" if worse else state, key), []).append(one)
    return [_problem(f"{state}:{i}", state, key, found) for i, ((state, key), found) in enumerate(merged.items())]


def one_of(row: dict) -> dict[str, str]:
    """What went wrong -> the first way it was put, over all the calls of a caller (`same`, from gate.py)."""
    return {f: group[0] for group in row.get("same") or [] for f in group}


def _count(side: Optional[dict], keys: frozenset[str]) -> int:
    if not side:
        return 0
    if NOT_MADE in keys:
        return side["runs"] - len(side.get("calls") or [])
    if not side.get("calls"):  # only totals, no list of calls
        return side["runs"] - side["passed"] if keys & set(side["failed_checks"]) else 0
    return sum(bool(keys & set(c["failed_checks"])) for c in side["calls"])


def _state(x: dict, now: int, was: int) -> str:
    """Whether it is the change's doing. Once in a while, in a caller who otherwise does as well as before, can be
    chance: a risk."""
    before, after = x["before"], x["after"]
    worse = not before or not before["runs"] or now / after["runs"] > was / before["runs"]
    if x["verdict"] in BAD or x["verdict"] is None and x["target"]:  # None: stopped before the end
        return "problem" if x["target"] or worse else "old"
    return "old" if was else "risk"


def _problem(id_: str, state: str, key: str, found: list[tuple]) -> dict:
    seeds = [x for x, *_ in found]
    keys = frozenset().union(*(k for _, k, *_ in found))
    calls = _calls(seeds, keys)
    detail = _made(sum(now for *_, now, _ in found), _sum(seeds, "after", "runs"))
    before = _sum(seeds, "before", "runs")
    if before:
        detail += f", was {sum(was for *_, was in found)} of {before}"
    if state == "old":
        detail = "Also happened before the change"
    return _row(id_, state, _sentence(seeds, keys) or _capital(key), detail, calls=calls)


def _sentence(seeds: list[dict], keys: frozenset[str]) -> Optional[str]:
    """As the clearest call puts it."""
    said = [p for x in seeds for c in x["after"].get("calls") or [] for k, p in _said(c) if k in keys]
    return min(said, key=lambda p: p["at"] is None)["text"] if said else None
