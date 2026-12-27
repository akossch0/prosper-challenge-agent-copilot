"""What a change's card says about its checks: which words, in which state and order, with which counts and calls."""

import pytest

from copilot import check_rows
from tests.helpers import fake_seed_calls
from tests.test_proposals import CLINIC, MOVE_RULE, apply, check, edit, look, make, step

HELD = {"rule_id": "held", "target": False, "before": {"status": "enforced"}, "after": {"status": "enforced"}}


@pytest.fixture
def calls(client, monkeypatch):
    return fake_seed_calls(monkeypatch, CLINIC)


def call(id_, *problems):
    """A judged call. A problem is (key, sentence, at)."""
    return {
        "call_id": id_,
        "passed": not problems,
        "failed_checks": [k for k, *_ in problems],
        "problems": [{"text": text, "at": at} for _, text, at in problems],
        "remarks": [],
        "read": True,
    }


def side(*calls):
    failed = list(dict.fromkeys(f for c in calls for f in c["failed_checks"]))
    passed = sum(c["passed"] for c in calls)
    return {"runs": len(calls), "passed": passed, "calls": list(calls), "failed_checks": failed, "call_ids": []}


def seed(id_, verdict, after, before=None, target=False, **more):
    return {
        "seed_id": id_,
        "name": id_,
        "target": target,
        "verdict": verdict,
        "after": after,
        "before": before,
        **more,
    }


def shown(*seeds, calls="passed", **more) -> dict:
    gate = {"calls": calls, "seeds": list(seeds), "reasons": [], "rules": [HELD], "calls_on_older_draft": False}
    gate |= more.pop("gate", {})
    base = {"state": "ready", "clashes": [], "broken_callers": [], "trade_off": "", "estimate": {"calls": 9}}
    return {**base, "record": None, "gate": gate, **more}


def lines(rows) -> list[tuple]:
    """State and words, then the count beside them and what is under them, when there is any."""
    return [tuple(x for x in (r["state"], r["text"], r["value"], r["detail"]) if x) for r in rows]


LOST = ("lost", "The old visit was never cancelled", 14)
SLOW = ("slow", "Hung up before the end", None)


def test_every_row_in_its_place():
    found = shown(
        seed("moves", "fixed", side(call("a1"), call("a2")), side(call("b1", LOST), call("b2")), target=True),
        seed("books", "regressed", side(call("a3", LOST), call("a4", LOST), call("a5")), side(*[call("b3")] * 3)),
        seed("cancels", "unsteady", side(call("a6", SLOW), call("a7")), side(call("b4", SLOW))),
        seed("asks", "passes", side(call("a8"))),
        seed("retries", "passes", side(call("a9"))),
        seed("unknown", "unaffected", None),
        clashes=[{"text": "Another change edits pick_slot too."}],
        broken_callers=[{"id": "sd_x", "name": "Wants a person"}],
        trade_off="Calls take a little longer.",
        gate={
            "reasons": [{"from": "graph", "text": "The step move_slot has no way out."}],
            "calls_on_older_draft": True,
        },
    )
    rows = check_rows.rows(found)
    assert lines(rows) == [
        ("problem", "Another change edits Pick slot too"),
        ("problem", "The step Move slot has no way out"),
        ("problem", "The old visit was never cancelled", "2 of 3 calls, was 0 of 3"),
        ("ok", "Fixes the problem", "2 of 2 calls, was 1 of 2"),
        ("ok", "Other callers still fine", "2 of 4"),
        ("risk", "Calls take a little longer"),
        ("risk", "'Wants a person' expects to end in a step that this removes"),
        ("risk", "The agent was edited after these calls"),
        ("old", "Hung up before the end", "Also happened before the change"),
    ]
    assert len({r["id"] for r in rows}) == len(rows)
    lost = rows[2]["calls"]
    assert [c["call_id"] for c in lost] == ["a3", "a4", "a5", "b3", "b3", "b3"]
    assert lost[0] == {"call_id": "a3", "side": "after", "passed": False, "at": 14} and lost[2]["at"] is None


def test_a_target_that_still_fails_has_its_problem_and_no_tick():
    x = seed("moves", "still_fails", side(call("a1", LOST), call("a2")), side(call("b1", LOST)), target=True)
    rows = check_rows.rows(shown(x, calls="failed"))
    assert lines(rows)[0] == ("problem", "Doesn't fix it yet", "1 of 2 calls", LOST[1])
    assert [r["state"] for r in rows] == ["problem", "holds"]
    assert rows[0]["ask"] == [LOST[1]]  # the words on the card alone would not tell the copilot what to fix


def test_once_in_a_while_can_be_chance():
    x = seed("books", "unsteady", side(call("a1", LOST), call("a2"), call("a3")), side(*[call("b1")] * 3))
    rows = check_rows.rows(shown(x))
    assert lines(rows)[-1] == ("risk", LOST[1], "1 of 3 calls, was 0 of 3")


def test_one_problem_in_two_callers_is_one_row():
    rows = check_rows.rows(
        shown(
            seed("a", "fails", side(call("a1", LOST)), target=True),
            seed("b", "fails", side(call("a2", ("lost", "Two visits now", 9)), call("a3")), target=True),
        )
    )
    assert lines(rows)[0] == ("problem", "Doesn't work yet for the callers it is for", "1 of 3 calls", LOST[1])
    assert len(rows[0]["calls"]) == 3


def test_the_same_in_other_words_is_one_row():
    other = ("two", "She has two visits now", 20)
    x = seed("a", "still_fails", side(call("a1", LOST), call("a2", other)), side(call("b1", other)), target=True)
    x["same"] = [["lost", "two"]]
    assert check_rows.rows(shown(x))[0]["ask"] == [LOST[1]]
    x["same"] = []
    row = check_rows.rows(shown(x))[0]
    assert row["ask"] == [LOST[1], other[1]] and row["detail"] == f"{LOST[1]}\n{other[1]}"
    assert len(row["calls"]) == len({c["call_id"] for c in row["calls"]})


def test_while_they_run():
    seeds = [
        seed("moves", None, side(call("a1"), call("a2")), side(), target=True),
        seed("books", None, side(call("a3"))),
        seed("asks", None, side()),
    ]
    rows = check_rows.rows(shown(*seeds, calls="running", state="checking"))
    assert lines(rows)[:2] == [
        ("running", "Does it fix the problem?", "2 of 2 done"),
        ("running", "Are other callers still fine?", "1 of 1 done"),
    ]
    seeds[0]["after"]["planned"] = 5
    assert check_rows.rows(shown(*seeds, calls="running"))[0]["value"] == "2 of 5 done"
    rows = check_rows.rows(shown(*[{**x, "after": side(), "before": None} for x in seeds], calls="running"))
    assert lines(rows)[0] == ("running", "Does it work for the callers it is for?")


def test_a_target_that_never_got_there():
    x = seed("moves", "not_reached", side(call("a1")), target=True)
    rows = check_rows.rows(shown(x, calls="failed"))
    assert lines(rows)[0][:2] == (
        "problem",
        "'moves' never got to what changed, so no call shows that it helps",
    )
    assert not any(r["id"] == "aim" for r in rows)


def test_a_first_draft_has_nothing_that_is_still_so():
    rows = check_rows.rows(shown(seed("asks", "passes", side(call("a"))), gate={"rules": []}), first_draft=True)
    assert lines(rows) == [("ok", "Callers fine", "1 of 1")]


def test_not_tested():
    assert lines(check_rows.rows(shown(calls="not_run")))[0] == ("untested", "Not tested with calls yet")
    assert [r["state"] for r in check_rows.rows(shown(calls="not_run", estimate=None))] == ["holds"]
    seen = shown(calls="not_run", state="applied", estimate=None, record={"accepted": ["calls_not_run"]})
    assert lines(check_rows.rows(seen))[0] == ("untested", "Not tested with calls")


def test_a_gate_from_before_there_were_sentences():
    """Its calls have the words of the checks only, or aren't listed at all."""
    after = side(call("a1", LOST), call("a2"))
    for c in after["calls"]:
        for new in ("problems", "remarks", "read"):
            del c[new]
    x = seed("moves", "still_fails", after, side(call("b1")), target=True)
    said = ("problem", "Doesn't work yet for the callers it is for", "1 of 2 calls", "Lost")
    assert lines(check_rows.rows(shown(x)))[0] == said
    del after["calls"], x["before"]["calls"]
    rows = check_rows.rows(shown(x))
    assert lines(rows)[0] == said and rows[0]["calls"] == []


def rule(id_, before, after="enforced", guideline=None, **more) -> dict:
    was = before and {"status": before}
    return {
        "rule_id": id_,
        "guideline_id": guideline,
        "target": False,
        "text": f"Says {id_}.",
        "before": was,
        "after": {"status": after},
    } | more


def kept(*rules, **how) -> list[tuple]:
    rows = check_rows.rows(shown(calls="not_run", estimate=None, gate={"rules": list(rules)}), **how)
    return [line[1:] for line in lines(rows)]


def test_what_no_path_can_break():
    held, open_ = rule("held", "enforced"), rule("still", "not_enforced", "not_enforced")
    assert kept(held) == kept(held, rule("new", "not_checkable")) == [("Breaks no guideline",)]
    assert kept(held, rule("keep", "not_enforced")) == [
        ("No path can break this any more", "Says keep."),
        ("Breaks no guideline",),
    ]
    assert kept(held, open_) == [("Breaks no guideline it kept before",)]
    assert kept(open_) == []
    # Two checks of one guideline are one, and it is broken when either is.
    assert kept(rule("a", "enforced", guideline="g"), rule("b", "not_enforced", "not_enforced", guideline="g")) == []


def test_a_guideline_that_the_agent_breaks_today():
    new = rule("new", None, "not_enforced", target=True)
    rows = check_rows.rows(shown(calls="not_run", estimate=None, gate={"rules": [new]}))
    assert lines(rows) == [("problem", "The agent breaks it today")]
    assert rows[0]["ask"] == ["The agent can still break this guideline: Says new."]


def test_a_first_draft_counts_the_guidelines_it_keeps():
    two = [rule("a", None, guideline="g1"), rule("b", None, guideline="g1"), rule("c", None, guideline="g2")]
    assert kept(*two, first_draft=True) == [("Breaks no guideline", "2 checked in code")]
    open_ = rule("d", None, "not_enforced", guideline="g2")
    assert kept(*two, open_, first_draft=True) == [("Breaks 1 of 2 guidelines",)]


# ---- on real proposals -------------------------------------------------------------------------------


def test_the_card_before_and_after_its_calls(client, calls):
    calls.bad[("sd_move", "before")] = 1
    pid = make("change", seed_ids=["sd_move"], effect="Moves end with one appointment.", trade_off="Longer calls.")
    p = look(client, pid)
    assert (p["aim"], p["effect"]) == ("Moves end with one appointment.", "")
    assert [r["state"] for r in p["checks"]] == ["untested", "holds", "risk"]
    p = check(pid)
    assert "seconds_left" not in p["gate"]["progress"]
    assert all(x["after"]["live"] == [] for x in p["gate"]["seeds"] if x["after"])
    assert lines(p["checks"]) == [
        ("ok", "Fixes the problem", "3 of 3 calls, was 1 of 2"),
        ("ok", "Other callers still fine", "4 of 4"),
        ("holds", "Breaks no guideline it kept before"),
        ("risk", "Longer calls"),
    ]
    status, out = apply(client, pid)
    assert status == 200 and lines(out["proposal"]["checks"]) == lines(p["checks"])


def test_an_older_kind_of_proposal_has_rows_too(client, calls):
    p = look(client, make(effect="It helps."))
    assert (p["aim"], p["effect"]) == ("", "It helps.")
    p = check(p["id"])
    assert (p["checks"][0]["state"], p["checks"][0]["text"]) == ("ok", "Works for the callers it is for")
    rule = look(client, make("rules", [{"op": "add_rule", "rule": MOVE_RULE}]))
    assert "untested" not in [r["state"] for r in rule["checks"]]  # there is nothing to call about


def test_what_the_graph_check_says_comes_first(client, calls):
    lost = [{"op": "set_requires", "transition": "identity_verified", "tools": []}]
    pid = make(ops=lost)
    edit(client, lambda c: step(c, "confirm").update(name="confirm"))
    states = [r["state"] for r in look(client, pid)["checks"]]
    assert states[0] == "problem" and "holds" not in states


def test_how_long_is_left_while_they_run(client, calls, monkeypatch):
    import asyncio

    from app.db import session_scope
    from copilot import gate, proposals

    begun = []

    async def forever(*args, **kw):
        begun.append(1)
        if len(begun) <= gate.MAX_PARALLEL:
            kw["on_start"]()
            kw["on_call"](f"call-{len(begun)}")
        await asyncio.Event().wait()

    monkeypatch.setattr(gate, "run_seed", forever)
    pid = make()

    async def go():
        with session_scope() as s:
            proposals.begin_calls(s, pid)
        task = asyncio.create_task(gate.run(pid))
        await asyncio.sleep(0.2)
        now = gate.shown(pid)["gate"]
        left = now["progress"]["seconds_left"], sorted(live(now))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return left

    def live(g):
        return [i for x in g["seeds"] for side in ("before", "after") if x[side] for i in x[side]["live"]]

    left, on_the_phone = asyncio.run(go())
    assert left == 2 * gate.SECONDS_PER_CALL  # nine calls, six at once
    assert on_the_phone == [f"call-{i}" for i in range(1, 7)]  # to follow them
    with session_scope() as s:
        proposals.fail_interrupted(s)
    stopped = look(client, pid)["gate"]
    assert "seconds_left" not in stopped["progress"] and live(stopped) == []
