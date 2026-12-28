"""Proposals: free checks, test calls on command, applying with what was seen, and the record a version keeps."""

import asyncio
import json
import time

import pytest

from app import store
from app.db import session_scope
from app.launch import LaunchError, prepare_call
from app.settings import CALL_SETS_DIR
from copilot import chats, context, gate, judging, proposals, stream
from copilot.ops import OpError
from tests.helpers import fake_seed_calls

CLINIC = "clinic_scheduler"
AGENT = f"/api/agents/{CLINIC}"

MOVE_RULE = {
    "id": "rule_move",
    "guideline_id": "gl_move",
    "text": "After a move, the old appointment is cancelled.",
    "type": "leads_to",
    "a": [{"kind": "transition", "ref": "tr_e1bc064b"}],
    "b": [{"kind": "side_effect", "ref": "appointment_cancelled"}],
    "when": [{"kind": "side_effect", "ref": "appointment_booked"}],
    "endings": "good",
    "good_endings": ["step_d0c4047c"],
}
# A separate way through for moves, left only once both tools did their job.
MOVE_FIX = [
    {"op": "add_step", "name": "find_new_day", "instructions": "Ask for a day.", "tools": ["find_open_slots"]},
    {
        "op": "add_step",
        "name": "move_slot",
        "instructions": "Book the new one, then cancel the old one.",
        "tools": ["find_open_slots", "book_appointment", "cancel_appointment"],
    },
    {"op": "add_transition", "step": "find_new_day", "name": "new_day", "guard": "Named a day.", "target": "move_slot"},
    {
        "op": "add_transition",
        "step": "move_slot",
        "name": "moved",
        "guard": "Booked and cancelled.",
        "target": "confirm",
        "requires": ["book_appointment", "cancel_appointment"],
    },
    {"op": "retarget_transition", "transition": "appointment_found", "target": "find_new_day"},
]


def rule_ids(config: dict) -> list[str]:
    return [r["id"] for g in config["guidelines"] for r in g["checks"]]


def make(kind="graph", ops=None, **kw) -> str:
    """A finished proposal, waiting for its gate."""
    with session_scope() as s:
        if kind == "graph":
            kw.setdefault("seed_ids", ["sd_move"])
        row = proposals.create(s, CLINIC, kind=kind, ops=ops or MOVE_FIX, title=f"A {kind} change", **kw)
        proposals.finish(s, row.id)
        return row.id


@pytest.fixture
def calls(client, monkeypatch):
    return fake_seed_calls(monkeypatch, CLINIC)


def check(pid: str) -> dict:
    """Press "Run test calls", and wait."""
    with session_scope() as s:
        proposals.begin_calls(s, pid)
    return asyncio.run(gate.run(pid))


def phoning(p: dict) -> int:
    return sum(x[side]["running"] for x in p["gate"]["seeds"] for side in ("before", "after") if x[side])


def seeds_of(p: dict) -> dict[str, dict]:
    return {x["seed_id"]: x for x in p["gate"]["seeds"]}


def counts(seed: dict) -> tuple:
    """((passed, runs) before, (passed, runs) after, verdict)."""
    sides = [seed[side] and (seed[side]["passed"], seed[side]["runs"]) for side in ("before", "after")]
    return (*sides, seed["verdict"])


def refused(client, pid, verb="apply", **body) -> dict:
    r = client.post(f"/api/proposals/{pid}/{verb}", json=body)
    assert r.status_code == 409, r.json()
    return r.json()["detail"]


def apply(client, pid, **body):
    r = client.post(f"/api/proposals/{pid}/apply", json=body)
    return r.status_code, r.json().get("detail") or r.json()


def draft(client):
    return client.get(AGENT).json()["draft"]


# ---- free checks ---------------------------------------------------------------------------


def test_lint_and_the_graph_check_are_there_at_once_and_make_no_call(client, calls):
    rule = make("rules", [{"op": "add_rule", "rule": MOVE_RULE}])
    p = look(client, rule)
    # A new check on its own card: that today's graph can break it is why it is there.
    assert (p["state"], p["gate"]["graph"], p["gate"]["calls"], p["estimate"]) == ("ready", "passed", "not_run", None)
    p = look(client, make(depends_on=rule, rule_ids=["rule_move"]))
    g = p["gate"]
    assert (p["state"], g["graph"], g["calls"], g["reasons"]) == ("ready", "passed", "not_run", [])
    move = next(r for r in g["rules"] if r["rule_id"] == "rule_move")
    assert (move["target"], move["before"]["status"], move["after"]["status"]) == (True, "not_enforced", "enforced")
    assert p["estimate"] == {"calls": 9, "callers": 5, "targets": 1, "cost_usd": 0.33, "seconds": 110}
    assert p["guidelines"] == [
        {"id": "gl_move", "text": "When a caller moves an appointment, the old one is cancelled."}
    ]
    assert calls.made == []


@pytest.mark.parametrize(
    "ops, kw, reason",
    [
        ([{"op": "set_requires", "transition": "day_preferred", "tools": ["cancel_appointment"]}], {}, "waits for"),
        ([{"op": "set_requires", "transition": "identity_verified", "tools": []}], {}, "was enforced and no longer is"),
        (MOVE_FIX[:3], {"rule_ids": ["rule_booked"]}, "can still be broken"),
    ],
    ids=["lint", "lost", "target still open"],
)
def test_what_fails_the_graph_check(client, calls, ops, kw, reason):
    p = look(client, make(ops=ops, **kw))
    assert p["gate"]["graph"] == "failed" and {r["from"] for r in p["gate"]["reasons"]} == {"graph"}
    assert reason in p["gate"]["reasons"][0]["text"]


def test_a_rule_that_cannot_be_checked_fails(client, calls):
    p = look(client, make("rules", [{"op": "add_rule", "rule": {**MOVE_RULE, "good_endings": []}}]))
    assert p["gate"]["graph"] == "failed" and "can't be checked" in p["gate"]["reasons"][0]["text"]


def test_the_free_checks_follow_the_draft(client, calls):
    pid = make()
    assert look(client, pid)["gate"]["graph"] == "passed"
    edit(client, lambda c: step(c, "verify_identity")["edges"][0].update(target="nowhere"))
    p = look(client, pid)  # the user broke something else: that is not this change's doing
    assert p["gate"]["graph"] == "passed" and p["estimate"] is None
    assert refused(client, pid, "test")["code"] == "cannot_run"


def test_lines_nobody_checks_are_named(client, calls):
    p = look(client, make(ops=[{"op": "set_instructions", "step": "emergency", "text": "Call 911."}]))
    assert [x["id"] for x in p["uncovered"]] == ["gl_emergency"]
    assert look(client, make(ops=[{"op": "set_guard", "transition": "day_preferred", "text": "x"}]))["uncovered"] == []


# ---- test calls ----------------------------------------------------------------------------


def test_about_ten_calls_with_the_effort_where_the_problem_is(client, calls):
    calls.bad[("sd_move", "before")] = 1
    p = check(make())
    seeds = seeds_of(p)
    assert (p["state"], p["gate"]["calls"], p["gate"]["reproduced"]) == ("ready", "passed", True)
    assert counts(seeds["sd_move"]) == ((1, 2), (3, 3), "fixed") and seeds["sd_move"]["target"]
    for other in ("sd_book", "sd_talkative", "sd_cancel", "sd_retry"):
        assert counts(seeds[other]) == (None, (1, 1), "passes")
    # Who isn't in the records never gets as far as what changed. The graph says so.
    assert counts(seeds["sd_unknown"]) == (None, None, "unaffected")
    assert len(calls.made) == 9 and p["gate"]["progress"] == {"done": 9, "total": 9}
    assert p["gate"]["cost_usd"] == pytest.approx(0.09)
    assert [c["passed"] for c in seeds["sd_move"]["before"]["calls"]] == [False, True]


@pytest.mark.parametrize(
    "bad, expected, calls_",
    [
        ({"after": 1}, ((3, 3), (2, 3), "unsteady"), "passed"),  # once in three can be chance
        ({"after": 2}, ((3, 3), (1, 3), "regressed"), "failed"),
        ({"after": 2, "before": 2}, ((1, 3), (1, 3), "unsteady"), "passed"),  # it was no better before
    ],
)
def test_one_failure_of_somebody_else_is_looked_into(client, calls, bad, expected, calls_):
    calls.bad.update({("sd_book", side): n for side, n in bad.items()})
    p = check(make())
    assert counts(seeds_of(p)["sd_book"]) == expected and p["gate"]["calls"] == calls_
    assert len(calls.made) == 9 + 5 and p["gate"]["progress"] == {"done": 14, "total": 14}
    # What was planned grew with the extra calls, and every call planned was made.
    sides = [x[side] for x in p["gate"]["seeds"] for side in ("before", "after") if x[side]]
    assert [x["planned"] for x in sides] == [x["runs"] for x in sides] and phoning(p) == 0
    if calls_ == "failed":
        assert p["gate"]["reasons"] == [
            {
                "from": "calls",
                "text": "'Books a new appointment' went well in 1 of 3 calls, and in 3 of 3 before the change: "
                "the caller hung up in confirm, expected to end in confirm.",
            }
        ]


FOUND = ("transition", {"transition_id": "tr_e1bc064b", "function": "appointment_found"})
BOOKED, CANCELLED = (("side_effect", {"kind": f"appointment_{what}"}) for what in ("booked", "cancelled"))


@pytest.fixture
def old_lost(client, monkeypatch):
    """The demo's problem in the draft: a move gives the old appointment up before there is a new one."""
    broken = json.loads((CALL_SETS_DIR / "demo" / "versions" / "v3.json").read_text())
    edit(client, lambda c: (c.clear(), c.update(broken)))
    calls = fake_seed_calls(monkeypatch, CLINIC)
    calls.went[("sd_move", "before")] = [FOUND, CANCELLED, BOOKED]
    return calls


WRONG_FIX = [{"op": "retarget_transition", "transition": "appointment_found", "target": "find_new_time"}]


@pytest.mark.parametrize("about", ["sd_move", "sd_book"])
def test_a_fix_that_books_first_and_never_cancels_fails_whoever_it_is_about(client, old_lost, about):
    """The graph check is fine with it. The caller who moves failed before as well, for another reason."""
    old_lost.went[("sd_move", "after")] = [FOUND, BOOKED]
    p = check(make(ops=WRONG_FIX, seed_ids=[about], rule_ids=["rule_keep"]))
    assert p["gate"]["graph"] == "passed" and p["gate"]["calls"] == "failed"
    moves = seeds_of(p)["sd_move"]
    assert (moves["before"]["passed"], moves["after"]["passed"], moves["after"]["runs"]) == (0, 0, 3)
    assert moves["verdict"] == ("still_fails" if about == "sd_move" else "regressed")
    (reason,) = [r["text"] for r in p["gate"]["reasons"]]
    assert "the old appointment is still there, so the caller now has two" in reason
    if about == "sd_book":
        assert reason == (
            "'Moves an appointment' went well in 0 of 3 calls, and in 0 of 3 before the change. New with the change, in "
            "every call: the old appointment is still there, so the caller now has two; broke the rule 'Once a move is "
            "booked, the old appointment is cancelled before the call ends.'."
        )
    assert apply(client, p["id"])[0] == 409  # it says so, and doesn't block
    assert apply(client, p["id"], accept=["calls_failed"])[0] == 200


def test_a_reason_that_was_there_before_is_no_damage(client, old_lost):
    """The change is about something else, and the caller who moves fails as they always did."""
    old_lost.went[("sd_move", "after")] = [FOUND, CANCELLED, BOOKED]
    p = check(make(ops=INSTRUCT, seed_ids=["sd_book"]))
    assert counts(seeds_of(p)["sd_move"]) == ((0, 3), (0, 3), "unsteady")
    assert (p["gate"]["calls"], p["gate"]["reasons"]) == ("passed", [])


def test_a_new_reason_in_some_of_the_calls_can_be_chance():
    def side(*calls):
        checks = [{"failed_checks": list(c)} for c in calls]
        return {
            "runs": len(calls),
            "passed": 0,
            "calls": checks,
            "failed_checks": sorted({f for c in calls for f in c}),
        }

    before = side(["old"], ["old"], ["old"])
    assert gate._new_reasons({"before": before, "after": side(["old", "new"], ["new"], ["new"])}) == ["new"]
    assert gate._new_reasons({"before": before, "after": side(["old"], ["new"], ["new"])}) == []


def test_a_target_that_fails_once_fails_the_calls_with_its_real_count(client, calls):
    calls.bad[("sd_move", "after")] = 1
    p = check(make())
    assert counts(seeds_of(p)["sd_move"]) == ((2, 2), (2, 3), "still_fails")
    assert p["gate"]["calls"] == "failed" and "2 of 3" in p["gate"]["reasons"][0]["text"] and p["state"] == "ready"


def test_calls_already_made_on_the_same_agent_are_reused(client, calls):
    pid = make()
    check(pid)
    first = len(calls.made)
    guard = [{"op": "set_guard", "transition": "day_preferred", "text": "They named a day."}]
    assert look(client, make(ops=guard))["estimate"]["calls"] == 7  # two of nine were made for the first one
    # Pressing the button again means new calls on the change.
    check(pid)
    assert calls.made[first:].count(("sd_move", "after")) == 3 and ("sd_move", "before") not in calls.made[first:]


def test_who_is_reached_goes_by_their_calls_when_there_are_any(client, calls):
    """The fake calls go through the steps named here; the change is to pick_slot."""
    calls.paths = {"sd_cancel": ["greeting", "cancel_reason", "confirm"], "sd_move": ["greeting", "pick_slot"]}
    check(make(seed_ids=["sd_cancel", "sd_move"]))  # their calls on the agent before
    p = look(client, make(ops=INSTRUCT, seed_ids=["sd_book"]))
    with session_scope() as s:
        row = proposals.get(s, p["id"])
        planned = {c.seed_id: c.reached for c in gate.plan(s, row, row.base_config, row.config)}
    assert planned["sd_cancel"] is False and planned["sd_move"] is True and planned["sd_unknown"] is False
    # A change that every step feels reaches everybody.
    p = check(make(ops=[{"op": "set_persona", "text": "Kind."}]))
    assert "unaffected" not in {x["verdict"] for x in p["gate"]["seeds"]}


def test_calls_that_break_off_do_not_leave_the_card_running(client, calls, monkeypatch):
    pid = make()
    monkeypatch.setattr(judging, "judge", lambda *a: 1 / 0)
    p = check(pid)
    assert (p["state"], p["gate"]["calls"]) == ("ready", "error")
    assert p["gate"]["reasons"][-1] == {"from": "calls", "text": "The test calls broke off. Run them again."}
    assert refused(client, pid)["missing"] == ["calls_failed"]


def test_stopping_keeps_what_ran_and_a_restart_stops_them(client, calls, monkeypatch):
    pid = make()
    real, begun = gate.run_seed, []

    async def slow(*args, **kw):
        begun.append(1)
        if len(begun) > 4:
            kw["on_start"]()
            await asyncio.Event().wait()
        return await real(*args, **kw)

    monkeypatch.setattr(gate, "run_seed", slow)
    assert client.post(f"/api/proposals/{pid}/test").json()["state"] == "checking"
    until(lambda: look(client, pid)["gate"]["progress"]["done"] == 4)
    until(lambda: phoning(look(client, pid)) == 5)
    assert refused(client, pid, "test")["code"] == "not_ready"
    assert refused(client, pid)["missing"] == ["calls_stopped"]
    p = client.post(f"/api/proposals/{pid}/test/stop").json()
    assert (p["state"], p["gate"]["calls"]) == ("ready", "stopped")
    assert sum(y["runs"] for x in p["gate"]["seeds"] for y in (x["before"], x["after"]) if y) == 4
    assert phoning(p) == 0
    assert refused(client, pid)["missing"] == ["calls_stopped"]

    with session_scope() as s:
        proposals.begin_calls(s, pid)
        proposals.fail_interrupted(s)
    assert look(client, pid)["gate"]["calls"] == "stopped"


def test_applying_while_they_run_stops_them(client, calls, monkeypatch):
    async def forever(*args, **kw):
        await asyncio.Event().wait()

    monkeypatch.setattr(gate, "run_seed", forever)
    pid = make()
    client.post(f"/api/proposals/{pid}/test")
    status, out = apply(client, pid, accept=["calls_stopped"])
    assert status == 200 and out["proposal"]["record"]["calls"] == "stopped"


def test_a_rule_or_nobody_to_call_has_nothing_to_run(client, calls):
    rule = make("rules", [{"op": "add_rule", "rule": MOVE_RULE}])
    assert refused(client, rule, "test")["code"] == "nothing_to_run"


# ---- applying ------------------------------------------------------------------------------

UNTESTED = {"accept": ["calls_not_run"]}


def until(condition):
    for _ in range(300):
        if condition():
            return
        time.sleep(0.01)
    raise AssertionError("never happened")


def test_apply_works_without_calls_when_that_was_seen(client, calls):
    pid = make()
    assert refused(client, pid) == {
        "code": "not_accepted",
        "message": "No test calls were made.",
        "missing": ["calls_not_run"],
    }
    assert draft(client)["revision"] == 1
    shown = look(client, pid)
    status, out = apply(client, pid, **UNTESTED)
    assert status == 200 and out["proposal"]["state"] == "applied" and out["applied"] == [pid]
    assert out["draft"]["revision"] == out["proposal"]["applied_revision"] == 2
    assert draft(client)["config"] == shown["config"] and calls.made == []
    assert refused(client, pid, **UNTESTED)["code"] == "not_ready"


def test_everything_that_failed_has_to_be_seen(client, calls):
    calls.bad[("sd_move", "after")] = 1
    lost = [{"op": "set_requires", "transition": "identity_verified", "tools": []}]
    pid = make(ops=lost)
    check(pid)
    edit(client, lambda c: c.update(persona="Edited."))
    detail = refused(client, pid, accept=["calls_failed"])
    assert detail["missing"] == ["graph_failed", "calls_on_older_draft"]
    status, out = apply(client, pid, accept=["graph_failed", "calls_failed", "calls_on_older_draft", "calls_stopped"])
    record = out["proposal"]["record"]
    assert status == 200 and record["accepted"] == ["graph_failed", "calls_failed", "calls_on_older_draft"]
    assert (record["graph"], record["calls"], record["calls_on_older_draft"]) == ("failed", "failed", True)
    assert {r["from"] for r in record["reasons"]} == {"graph", "calls"}
    assert draft(client)["config"]["persona"] == "Edited."


def edit(client, change) -> None:
    """The user edits the draft in the browser."""
    d = draft(client)
    change(d["config"])
    r = client.put(f"{AGENT}/draft", json={"config": d["config"], "base_revision": d["revision"]})
    assert r.status_code == 200


def step(config, name):
    return next(n for n in config["nodes"] if n["name"] == name)


def look(client, pid) -> dict:
    return client.get(f"/api/proposals/{pid}").json()


def test_an_edit_elsewhere_leaves_apply_open_and_says_the_calls_are_older(client, calls):
    pid = make()
    check(pid)
    assert look(client, pid)["gate"]["calls_on_older_draft"] is False
    before = draft(client)["config"]["persona"]
    edit(client, lambda c: c.update(persona="Edited meanwhile."))
    p = look(client, pid)
    assert (p["clashes"], p["gate"]["graph"], p["gate"]["calls_on_older_draft"]) == ([], "passed", True)
    # The preview is the change on their draft, so their edit does not look undone.
    assert p["config"]["persona"] == "Edited meanwhile." and "persona" not in p["diff"]["agent"]
    edit(client, lambda c: c.update(persona=before))
    assert look(client, pid)["gate"]["calls_on_older_draft"] is False  # undone is as if it never was
    edit(client, lambda c: c.update(persona="Edited meanwhile."))
    assert check(pid)["gate"]["calls_on_older_draft"] is False  # tested again, on the draft as it is
    assert apply(client, pid)[0] == 200
    after = draft(client)["config"]
    assert after["persona"] == "Edited meanwhile." and step(after, "move_slot")


def test_a_new_check_on_the_draft_does_not_make_the_calls_older(client, calls):
    """A caller can't hear a guideline."""
    pid = make()
    check(pid)
    edit(client, lambda c: c["guidelines"].append({"id": "gl_x", "text": "New.", "checks": [], "meta": {}}))
    assert look(client, pid)["gate"]["calls_on_older_draft"] is False


def retarget(config):
    step(config, "find_existing_for_reschedule")["edges"][0]["target"] = "pick_slot"


def remove_step(name, to):
    def change(config):
        config["nodes"] = [n for n in config["nodes"] if n["name"] != name]
        for e in [e for n in config["nodes"] for e in n["edges"]]:
            if e["target"] == name:
                e["target"] = to

    return change


def rename(config):
    step(config, "find_existing_for_reschedule")["name"] = "find_the_old_one"
    step(config, "ask_intent")["edges"][1]["target"] = "find_the_old_one"


INSTRUCT = [{"op": "set_instructions", "step": "pick_slot", "text": "Ours."}]


@pytest.mark.parametrize(
    "ops, change, clash",
    [
        (MOVE_FIX, retarget, ("transition", "appointment_found", "You also changed where appointment_found goes.")),
        (
            INSTRUCT,
            lambda c: step(c, "pick_slot")["task_messages"][0].update(content="Theirs."),
            ("step", "pick_slot", "You also changed the instructions of pick_slot."),
        ),
        (INSTRUCT, remove_step("pick_slot", "confirm"), ("step", "pick_slot", "You removed the step pick_slot.")),
        # The change does not touch confirm, it goes there.
        (MOVE_FIX, remove_step("confirm", "transfer"), ("agent", "", "needs something that is gone from your draft")),
        (INSTRUCT, lambda c: step(c, "pick_slot").update(tools=["book_appointment"]), None),  # another part of it
        (INSTRUCT, lambda c: step(c, "pick_slot")["task_messages"][0].update(content="Ours."), None),  # the same edit
        (MOVE_FIX, rename, None),
        (MOVE_FIX, lambda c: step(c, "find_existing_for_reschedule")["edges"][0].update(description="Found."), None),
        (MOVE_FIX, lambda c: step(c, "pick_slot").update(meta={"x": 1}), None),
    ],
    ids=["arrow", "words", "removed", "target gone", "other field", "same edit", "rename", "guard", "layout"],
)
def test_clashes_are_named_and_stop_apply_and_test_calls(client, calls, ops, change, clash):
    pid = make(ops=ops)
    edit(client, change)
    theirs = draft(client)
    p = look(client, pid)
    if clash is None:
        assert p["clashes"] == [] and p["config"] is not None
        return
    kind, name, text = clash
    assert [(c["kind"], c["name"]) for c in p["clashes"]] == [(kind, name)] and text in p["clashes"][0]["text"]
    assert p["config"] is None and p["diff"] is None and p["estimate"] is None
    for detail in (refused(client, pid, accept=["calls_not_run"]), refused(client, pid, "test")):
        assert detail["code"] == "clash" and detail["clashes"] == p["clashes"]
    assert draft(client) == theirs and look(client, pid)["state"] == "ready"


def test_an_agent_renamed_meanwhile_keeps_the_users_name_and_the_change_still_fits(client, calls):
    named = [{"op": "set_name", "text": "Theirs"}, *INSTRUCT]
    with session_scope() as s:
        pid = proposals.create(s, CLINIC, kind="change", ops=named, title="Built in parts").id
    edit(client, lambda c: c.update(name="Mine"))
    # While it is still being written, and in the part that comes after.
    p = look(client, pid)
    assert (p["state"], p["clashes"], p["config"]["name"]) == ("building", [], "Mine")
    assert [e["name"] for e in p["edits"]["agent"]] == ["pick_slot"]
    with session_scope() as s:
        proposals.extend(s, pid, [{"op": "set_persona", "text": "Calm."}])
        proposals.finish(s, pid)
    status, body = apply(client, pid, accept=["calls_not_run", "graph_failed"])
    assert status == 200, body
    config = draft(client)["config"]
    assert (config["name"], config["persona"], step(config, "pick_slot")["task_messages"][0]["content"]) == (
        "Mine",
        "Calm.",
        "Ours.",
    )
    assert look(client, pid)["in_draft"] is True


def test_a_change_of_the_name_alone_clashes_with_another_name(client, calls):
    pid = make("change", [{"op": "set_name", "text": "Theirs"}])
    edit(client, lambda c: c.update(name="Mine"))
    assert [c["text"] for c in look(client, pid)["clashes"]] == ["You also changed name."]


def test_the_ui_hears_when_an_edit_changes_a_proposal(client, calls):
    pid = make()
    gate.announce(pid)

    def heard():
        events = [e for e in stream._channels[CLINIC].recent if e["type"] == "proposal.updated"]
        return [len(e["proposal"]["clashes"]) for e in events if e["proposal"]["id"] == pid]

    start = len(heard())
    edit(client, lambda c: c.update(persona="One."))  # still fits, and no call was made: nothing new to say
    edit(client, retarget)
    client.post(f"{AGENT}/versions/1/restore")
    assert heard()[start:] == [1, 0]


def pair(**kw) -> tuple[str, str]:
    rule = make("rules", [{"op": "add_rule", "rule": MOVE_RULE}])
    return rule, make(depends_on=rule, rule_ids=["rule_move"], **kw)


def test_an_applied_change_says_whether_it_is_still_in_the_draft(client, calls):
    rule, pid = pair()
    dropped = make()
    client.post(f"/api/proposals/{dropped}/discard")
    assert [look(client, p)["in_draft"] for p in (pid, rule, dropped)] == [None, None, None]
    before = draft(client)["config"]
    status, out = apply(client, pid, accept=["calls_not_run"])
    assert status == 200 and out["proposal"]["in_draft"] is True and look(client, rule)["in_draft"] is True
    after = draft(client)["config"]
    # What an Undo goes back to, without the check that went in with it.
    assert client.get(f"/api/proposals/{pid}").json()["before"] == before

    def heard() -> list[tuple[str, bool]]:
        events = [e["proposal"] for e in stream._channels[CLINIC].recent if e["type"] == "proposal.updated"]
        return [(p["id"], p["in_draft"]) for p in events if p["state"] == "applied"]

    def say(config) -> list[tuple[str, bool]]:
        """What the UI is told about it."""
        start = len(heard())
        edit(client, lambda c: (c.clear(), c.update(config)))
        return sorted(heard()[start:])

    # An edit on its route, after which the check it was made for still holds: nothing to say.
    more = json.loads(json.dumps(after))
    step(more, "find_new_day")["edges"][0]["requires"] = ["find_open_slots"]
    assert say(more) == [] and look(client, pid)["in_draft"] is True
    # The old route put back by hand, with all the rest of the change still there. The check itself stays.
    old = json.loads(json.dumps(after))
    retarget(old)
    assert say(old) == [(pid, False)] and look(client, rule)["in_draft"] is True
    assert say(after) == [(pid, True)]
    assert say(before) == sorted([(pid, False), (rule, False)])
    snapshot = client.get(f"{AGENT}/copilot").json()["proposals"]
    assert {p["id"]: p["in_draft"] for p in snapshot} == {pid: False, rule: False, dropped: None}


def unkept_caller() -> str:
    with session_scope() as s:
        data = store.seed_dict(store.get_seed(s, "sd_move"))
        return store.create_seed(s, CLINIC, {**data, "name": "Asks twice"}, created_by="copilot", kept=False).id


STUCK = ["greeting", "verify_identity", "transfer"]  # on the front desk before anything the fix changes


def stuck(calls, *seed_ids: str) -> None:
    for seed_id in seed_ids:
        calls.paths[seed_id] = STUCK
        calls.bad.update({(seed_id, "before"): 9, (seed_id, "after"): 9})


def test_a_caller_who_never_gets_to_the_change_says_nothing_about_it(client, calls):
    """A caller who fails in verify_identity on any agent must not get a good fix marked as failed."""
    seed = unkept_caller()
    stuck(calls, seed)
    calls.bad[("sd_move", "before")] = 1
    pid = make(seed_ids=["sd_move", seed])
    assert look(client, pid)["keeps"]["callers"] == ["Asks twice"]  # nobody knows yet
    p = check(pid)
    assert counts(seeds_of(p)[seed]) == ((0, 2), (0, 3), "not_reached")
    assert (p["gate"]["calls"], p["gate"]["reasons"], p["gate"]["reproduced"]) == ("passed", [], True)
    # Nor is that caller kept, to fail on every later change.
    assert p["keeps"] is None and apply(client, pid)[0] == 200
    with session_scope() as s:
        assert store.get_seed(s, seed).kept is False


def test_a_fix_none_of_its_callers_got_to_is_not_shown_to_work(client, calls):
    stuck(calls, "sd_move")
    p = check(make())
    assert counts(seeds_of(p)["sd_move"])[-1] == "not_reached" and p["gate"]["reproduced"] is None
    assert (p["gate"]["calls"], [r["text"] for r in p["gate"]["reasons"]]) == (
        "failed",
        ["'Moves an appointment' never got to what changed, so no call shows that it helps."],
    )


def test_somebody_else_who_never_gets_there_is_no_damage(client, calls):
    calls.paths["sd_book"] = STUCK
    calls.bad[("sd_book", "after")] = 3  # and 3 of 3 before
    p = check(make())
    assert counts(seeds_of(p)["sd_book"]) == ((3, 3), (0, 3), "not_reached") and p["gate"]["calls"] == "passed"


def test_a_caller_who_breaks_the_check_on_a_way_around_the_change_counts(client, calls):
    around = {
        "id": "rule_around",
        "guideline_id": "gl_move",
        "text": "Never to the front desk from the greeting.",
        "type": "never_after",
        "a": [{"kind": "step", "ref": "greeting"}],
        "b": [{"kind": "step", "ref": "transfer"}],
    }
    edit(client, lambda c: next(g for g in c["guidelines"] if g["id"] == "gl_move")["checks"].append(ids(c, around)))
    stuck(calls, "sd_move")
    p = check(make(rule_ids=["rule_around"]))
    assert counts(seeds_of(p)["sd_move"])[-1] == "still_fails" and p["gate"]["calls"] == "failed"


def ids(config: dict, rule: dict) -> dict:
    """The rule with its steps by id."""
    named = {n["name"]: n["id"] for n in config["nodes"]}
    return {**rule, **{k: [{**a, "ref": named[a["ref"]]} for a in rule[k]] for k in ("a", "b")}}


def test_one_apply_keeps_the_check_and_the_caller(client, calls):
    seed = unkept_caller()
    assert "Asks twice" not in [x["name"] for x in client.get(f"{AGENT}/seeds").json()]
    rule, fix = pair(seed_ids=["sd_move", seed])
    keeps = {"checks": [MOVE_RULE["text"]], "callers": ["Asks twice"]}
    shown = look(client, fix)["keeps"]
    assert {k: shown[k] for k in keeps} == keeps and len(shown["goals"]) == 1
    status, out = apply(client, fix, **UNTESTED)
    assert status == 200 and out["applied"] == [rule, fix] and out["draft"]["revision"] == 2
    config = draft(client)["config"]
    assert "rule_move" in rule_ids(config) and step(config, "move_slot")
    assert look(client, rule)["state"] == "applied" and out["proposal"]["record"]["kept"] == keeps
    assert "Asks twice" in [x["name"] for x in client.get(f"{AGENT}/seeds").json()]


def test_or_leaves_them_out(client, calls):
    seed = unkept_caller()
    rule, fix = pair(seed_ids=[seed])
    status, out = apply(client, fix, keep=False, **UNTESTED)
    assert status == 200 and out["applied"] == [fix] and out["proposal"]["record"]["kept"] is None
    config = draft(client)["config"]
    assert "rule_move" not in rule_ids(config) and step(config, "move_slot")
    assert look(client, rule)["state"] == "ready" and look(client, rule)["clashes"] == []
    assert "Asks twice" not in [x["name"] for x in client.get(f"{AGENT}/seeds").json()]


def test_the_check_first_and_then_the_fix_works_too(client, calls):
    rule, fix = pair()
    assert apply(client, rule)[0] == 200
    p = look(client, fix)
    assert p["clashes"] == [] and p["keeps"] is None and p["gate"]["graph"] == "passed"
    assert apply(client, fix, **UNTESTED)[0] == 200 and draft(client)["revision"] == 3


def test_a_fix_outlives_the_check_it_was_made_for(client, calls):
    rule, fix = pair()
    client.post(f"/api/proposals/{rule}/discard")
    p = look(client, fix)
    assert p["keeps"] is None and p["clashes"] == []
    assert apply(client, fix, **UNTESTED)[0] == 200 and "rule_move" not in rule_ids(draft(client)["config"])


# ---- the version record --------------------------------------------------------------------


def save(client) -> dict:
    return client.post(f"{AGENT}/versions").json()["version"]


def test_a_version_carries_why_and_what_was_known(client, calls):
    assert client.get(f"{AGENT}/versions/1").json()["changes"] == []
    evidence = [{"call_id": "clinic_scheduler-099", "seq": 3, "note": "Not cancelled."}]
    _, fix = pair(why="Moves left the old one booked.", evidence=evidence)
    out = apply(client, fix, **UNTESTED)[1]
    (record,) = out["version"]["changes"]
    assert (record["proposal_id"], record["why"]) == (fix, "Moves left the old one booked.")
    assert record["guideline"]["id"] == "gl_move" and record["call_ids"] == ["clinic_scheduler-099"]
    assert (record["graph"], record["calls"], record["runs"]) == ("passed", "not_run", 0)
    assert record["accepted"] == ["calls_not_run"] and client.get(f"{AGENT}/versions").json()[0]["changes"] == [record]
    # The next version only has what came after.
    edit(client, lambda c: c.update(persona="By hand."))
    assert save(client)["changes"] == []
    edit(client, lambda c: c.update(persona="By hand again."))
    assert save(client)["changes"] == []


def test_a_change_that_was_undone_is_not_in_the_version(client, calls):
    before = draft(client)["config"]
    apply(client, make(), **UNTESTED)
    edit(client, lambda c: (c.clear(), c.update({**before, "persona": "Something else."})))
    assert save(client)["changes"] == []


def test_restoring_says_which_checks_would_break_again(client, calls):
    _, fix = pair()
    apply(client, fix, **UNTESTED)
    save(client)
    breaks = client.get(f"{AGENT}/versions/1/restore-check").json()["breaks"]
    assert [(b["id"], b["text"]) for b in breaks] == [("rule_move", MOVE_RULE["text"])] and "without" in breaks[0][
        "reason"
    ]
    assert client.get(f"{AGENT}/versions/2/restore-check").json() == {"breaks": []}
    assert client.get(f"{AGENT}/versions/9/restore-check").status_code == 404
    assert client.post(f"{AGENT}/versions/1/restore").status_code == 200  # never refused


def test_a_saved_version_says_which_guidelines_it_newly_breaks(client, calls):
    _, fix = pair()
    without = draft(client)["config"]
    apply(client, fix, **UNTESTED)
    fixed = draft(client)["config"]
    save(client)
    breaks = lambda n: client.get(f"{AGENT}/versions/{n}/breaks").json()["breaks"]  # noqa: E731
    assert breaks(1) == breaks(2) == []
    # The old graph under today's guidelines: the check that held is broken, and its guideline is named.
    edit(client, lambda c: (c.clear(), c.update({**without, "guidelines": fixed["guidelines"]})))
    save(client)
    line = next(g for g in fixed["guidelines"] if any(r["id"] == "rule_move" for r in g["checks"]))
    assert [(b["id"], b["text"]) for b in breaks(3)] == [(line["id"], line["text"])] and breaks(3)[0]["reason"]
    # Broken already: the next version doesn't say it again. Nor does one that takes the guideline out.
    edit(client, lambda c: c.update(persona="By hand."))
    save(client)
    assert breaks(4) == []
    assert client.get(f"{AGENT}/versions/9/breaks").status_code == 404


# ---- growing, and calls on a change --------------------------------------------------------


def test_a_proposal_grows_until_it_is_finished(client, calls):
    with session_scope() as s:
        pid = proposals.create(s, CLINIC, kind="graph", ops=MOVE_FIX[:1], title="Building", seed_ids=["sd_move"]).id
    with session_scope() as s:
        step = proposals.get(s, pid).ops[0]["id"]
        with pytest.raises(OpError):
            proposals.extend(s, pid, [{"op": "set_start", "step": "nope"}])
        assert len(proposals.get(s, pid).ops) == 1  # a bad op adds nothing
        row = proposals.extend(s, pid, MOVE_FIX[1:])
        assert len(row.ops) == len(row.op_lines) == 5 and row.ops[0]["id"] == step  # ids stay as they were
    assert refused(client, pid)["code"] == "not_ready"
    with session_scope() as s:
        proposals.finish(s, pid)
        with pytest.raises(proposals.ProposalError):
            proposals.extend(s, pid, MOVE_FIX[:1])


# ---- a person edits what it proposes -------------------------------------------------------


def by_hand(client, pid, *ops, status=200) -> dict:
    r = client.post(f"/api/proposals/{pid}/edit", json={"ops": list(ops)})
    assert r.status_code == status, r.text
    return r.json() if status == 200 else r.json()["detail"]


def new_step(client, pid) -> dict:
    return step(look(client, pid)["config"], "move_slot")


def test_a_proposed_step_can_be_edited_and_apply_takes_it_in(client, calls):
    pid = make()
    before, slot = draft(client), new_step(client, pid)
    moved, target = slot["edges"][0]["id"], step(before["config"], "transfer")["id"]
    p = by_hand(
        client,
        pid,
        {"op": "set_instructions", "step": slot["id"], "text": "Say the new day twice."},
        {"op": "set_guard", "transition": moved, "text": "Both are done."},
        {"op": "retarget_transition", "transition": moved, "target": target},
    )
    assert p["state"] == "ready" and draft(client)["revision"] == before["revision"]  # the draft is as it was
    slot = new_step(client, pid)
    assert slot["task_messages"][0]["content"] == "Say the new day twice."
    assert (slot["edges"][0]["description"], slot["edges"][0]["target"]) == ("Both are done.", "transfer")
    assert slot["edges"][0]["requires"] == ["book_appointment", "cancel_appointment"]
    assert (
        client.post(f"/api/proposals/{pid}/apply", json={"accept": ["calls_not_run", "graph_failed"]}).status_code
        == 200
    )
    assert step(draft(client)["config"], "move_slot") == slot


def test_the_checks_follow_an_edit_and_earlier_calls_count_as_older(client, calls):
    pid = make()
    assert check(pid)["gate"]["calls_on_older_draft"] is False
    slot = new_step(client, pid)
    p = by_hand(client, pid, {"op": "set_tools", "step": slot["id"], "tools": ["find_open_slots"]})
    assert p["gate"]["graph"] == "failed" and p["gate"]["calls_on_older_draft"] is True
    p = by_hand(client, pid, {"op": "set_tools", "step": slot["id"], "tools": slot["tools"]})
    assert p["gate"]["graph"] == "passed" and p["gate"]["calls_on_older_draft"] is False


def test_typing_on_keeps_one_op_and_the_copilot_is_told_whose_it_is(client, calls):
    pid = make()
    slot = new_step(client, pid)
    for text in ("Say", "Say it", "Say it once."):
        by_hand(client, pid, {"op": "set_instructions", "step": slot["id"], "text": text})
    by_hand(client, pid, {"op": "set_tools", "step": slot["id"], "tools": slot["tools"]})
    with session_scope() as s:
        row = proposals.get(s, pid)
        assert [o["op"] for o in row.ops[len(MOVE_FIX) :]] == ["set_instructions", "set_tools"]
        assert [line.endswith(proposals.BY_HAND) for line in row.op_lines] == [False] * len(MOVE_FIX) + [True, True]
        told = context.about_proposal(s, row, proposals.Frozen.now(s, CLINIC))
    assert "Say it once." in told and "Keep what the engineer edited by hand" in told


def test_an_edit_to_what_the_draft_changed_since_is_no_clash(client, calls):
    pid = make()
    edit(client, lambda c: step(c, "confirm")["task_messages"][0].update(content="Edited in the draft."))
    confirm = step(look(client, pid)["config"], "confirm")
    p = by_hand(client, pid, {"op": "set_instructions", "step": confirm["id"], "text": "Edited in the change."})
    assert p["clashes"] == []
    config = look(client, pid)["config"]
    assert step(config, "confirm")["task_messages"][0]["content"] == "Edited in the change." and step(
        config, "move_slot"
    )


def test_its_settings_can_be_edited_and_typing_on_keeps_one_op(client, calls):
    pid = make()
    before, confirm = draft(client), step(draft(client)["config"], "confirm")
    for text in ("You are", "You are brief."):
        by_hand(client, pid, {"op": "set_persona", "text": text})
    ops = [{"op": "set_name", "text": "Front desk"}, {"op": "set_voice", "voice": "Sarah"}]
    by_hand(client, pid, *ops, {"op": "set_model", "model": "gpt-6-luna"}, {"op": "set_start", "step": confirm["id"]})
    config = look(client, pid)["config"]
    assert (config["name"], config["persona"], config["initial_node"]) == ("Front desk", "You are brief.", "confirm")
    assert config["model"] == "gpt-6-luna" and config["voice_id"] != before["config"]["voice_id"]
    assert draft(client)["config"] == before["config"]
    with session_scope() as s:
        assert [o["op"] for o in proposals.get(s, pid).ops].count("set_persona") == 1


def test_its_guidelines_can_be_edited_and_come_with_their_checks(client, calls):
    pid = make("change", MOVE_FIX)
    lines = look(client, pid)["lines"]
    line = next(x for x in lines if x["checks"])
    assert {"kind", "name", "does"} == set(line["checks"][0]["path"]["a"][0])
    by_hand(client, pid, {"op": "reword_guideline", "guideline": line["id"], "text": "In other words."})
    full = look(client, pid)
    now = next(x for x in full["lines"] if x["id"] == line["id"])
    meta = next(g["meta"] for g in full["config"]["guidelines"] if g["id"] == line["id"])
    assert now["text"] == "In other words." and len(now["checks"]) == len(line["checks"])
    assert meta["reworded_from"] == line["text"]  # the app asks whether its check still fits
    fits = {"op": "reword_guideline", "guideline": line["id"], "text": "In other words.", "fits": True}
    by_hand(client, pid, fits, {"op": "add_guideline", "id": "gl_mine", "text": "One more."})
    full = look(client, pid)
    assert "reworded_from" not in next(g["meta"] for g in full["config"]["guidelines"] if g["id"] == line["id"])
    assert full["lines"][-1]["text"] == "One more."
    by_hand(client, pid, *({"op": "remove_guideline", "guideline": i} for i in (line["id"], "gl_mine")))
    assert [x["id"] for x in look(client, pid)["lines"]] == [x["id"] for x in lines if x["id"] != line["id"]]
    assert line["id"] in {g["id"] for g in draft(client)["config"]["guidelines"]}


def test_a_guideline_the_change_itself_adds_can_be_taken_out_with_its_check(client, calls):
    rule = {"id": "r_mine", "guideline_id": "gl_mine", "text": "Confirm before the end", "type": "leads_to"}
    rule |= {"a": [{"kind": "step", "ref": "greeting"}], "b": [{"kind": "step", "ref": "confirm"}]}
    own = [{"op": "add_guideline", "id": "gl_mine", "text": "Confirm it."}, {"op": "add_rule", "rule": rule}]
    pid = make("change", [*MOVE_FIX, *own])
    assert "gl_mine" in {x["id"] for x in look(client, pid)["lines"]}
    p = by_hand(client, pid, {"op": "remove_guideline", "guideline": "gl_mine"})
    assert "gl_mine" not in {x["id"] for x in look(client, pid)["lines"]} and p["edits"]["guidelines"] == []


def test_what_cannot_be_edited_by_hand(client, calls, monkeypatch):
    pid = make()
    slot = new_step(client, pid)
    text = {"op": "set_instructions", "step": slot["id"], "text": "Other words."}
    assert by_hand(client, pid, {**text, "step": "nope"}, status=422)["code"] == "bad_op"
    by_hand(client, pid, {"op": "remove_step", "step": slot["id"], "callers_go_to": None}, status=422)
    assert new_step(client, pid) == slot
    monkeypatch.setitem(chats._live, None, object())  # its chat is at work
    assert by_hand(client, pid, text, status=409)["code"] == "run_active"
    monkeypatch.delitem(chats._live, None)
    client.post(f"/api/proposals/{pid}/discard")
    assert by_hand(client, pid, text, status=409)["code"] == "not_ready"


def test_a_change_that_changes_nothing_is_refused(client):
    with pytest.raises(OpError, match="change nothing"):
        make(ops=[{"op": "set_requires", "transition": "slot_selected", "tools": []}])


def test_a_test_call_can_run_on_a_proposal(client):
    pid = make()
    prepared = prepare_call({"agent_id": CLINIC, "proposal_id": pid})
    assert prepared.config.node("move_slot") is not None
    assert prepared.recorder.version_number is None and prepared.recorder.meta["proposal_id"] == pid
    for body in ({"agent_id": CLINIC, "proposal_id": "nope"}, {"agent_id": "claim_status_caller", "proposal_id": pid}):
        with pytest.raises(LaunchError) as e:
            prepare_call(body)
        assert e.value.code == "unknown_proposal"


def test_deleting_the_agent_takes_its_proposals_along(client, calls):
    pid = make()
    assert client.delete(AGENT).status_code == 204
    assert client.get(f"/api/proposals/{pid}").status_code == 404


# ---- rules, notes and seeds over HTTP ------------------------------------------------------


def test_guidelines_over_http(client):
    out = client.get(f"{AGENT}/guidelines").json()
    assert out["revision"] == 1 and out["lines"][0]["id"] == "gl_verify" and out["lines"][0]["status"] == "enforced"
    assert out["lines"][0]["checks"][0]["summary"].startswith("Every path through the agent keeps it.")
    one = client.post(f"{AGENT}/rules/check", json={"rule": {**MOVE_RULE, "id": ""}}).json()
    assert one["graph"]["status"] == "not_enforced" and one["graph"]["path"][-1]["name"] == "confirm"
    assert client.get(f"{AGENT}/guidelines?ref=99").status_code == 404


def test_the_saved_callers_can_call_the_draft(client, calls):
    calls.bad[("sd_cancel", "before")] = 1
    assert client.get(f"{AGENT}/seeds").json()[0]["last_run"] is None
    r = client.post(f"{AGENT}/seed-runs", json={"seed_ids": ["sd_book", "sd_cancel"]})
    assert r.status_code == 202 and [x["last_run"]["running"] for x in r.json()] == [True, True]

    def runs():
        return {x["id"]: x["last_run"] for x in client.get(f"{AGENT}/seeds").json() if x["last_run"]}

    until(lambda: len(runs()) == 2 and not any(x["running"] for x in runs().values()))
    assert runs()["sd_book"]["passed"] is True and runs()["sd_book"]["on_draft"] is True
    assert runs()["sd_cancel"]["passed"] is False and "hung up" in runs()["sd_cancel"]["failed_checks"][0]
    assert [e["type"] for e in stream._channels[CLINIC].recent].count(
        "seed.updated"
    ) == 6  # asked for, on the call, over
    edit(client, lambda c: c.update(persona="Changed."))
    assert runs()["sd_book"]["on_draft"] is False
    assert client.post(f"{AGENT}/seed-runs", json={"seed_ids": ["nope"]}).status_code == 404
    assert len(client.post(f"{AGENT}/seed-runs").json()) == 6


def test_the_callers_can_call_a_proposed_change_as_often_as_one_likes(client, calls):
    p = make()
    url = f"{AGENT}/seeds?proposal_id={p}"

    def runs():
        return {x["id"]: x["last_run"] for x in client.get(url).json() if x["last_run"]}

    def call(*ids):
        r = client.post(f"{AGENT}/seed-runs", json={"seed_ids": list(ids), "proposal_id": p})
        assert r.status_code == 202, r.text
        until(lambda: runs() and not any(x["running"] for x in runs().values()))

    call("sd_book")
    first = runs()["sd_book"]
    assert first["passed"] is True and first["on_draft"] is True and calls.made == [("sd_book", "after")]
    call("sd_book")
    assert runs()["sd_book"]["call_id"] != first["call_id"] and len(calls.made) == 2
    # The list on the draft and the card know nothing of it.
    assert not any(x["last_run"] for x in client.get(f"{AGENT}/seeds").json())
    assert client.get(f"/api/proposals/{p}").json()["gate"]["calls"] == "not_run"
    assert client.get(f"/api/calls/{first['call_id']}").json()["call"]["meta"]["proposal_id"] == p

    # Its own test calls are newer, so they are what counts, until somebody calls again.
    call("sd_move")
    check(p)
    assert "sd_move" not in runs()
    call("sd_move")
    assert runs()["sd_move"]["passed"] is True

    edit(client, lambda c: c.update(persona="Changed."))
    assert runs()["sd_move"]["on_draft"] is False
    client.post(f"/api/proposals/{p}/discard")
    r = client.post(f"{AGENT}/seed-runs", json={"proposal_id": p})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_ready"


def test_a_saved_caller_can_be_followed_while_it_calls(client, calls):
    from app.models import Event

    lines = ("Hello.", "Hi, it's Dana.", "What can I do for you?")
    calls.live["sd_book"] = [Event(type="turn", step="greeting", data={"text": t}) for t in lines]
    calls.pace = 0.2

    def run():
        return next(x["last_run"] for x in client.get(f"{AGENT}/seeds").json() if x["id"] == "sd_book")

    def said(call_id):
        return [e["data"]["text"] for e in client.get(f"/api/calls/{call_id}").json()["events"] if e["type"] == "turn"]

    client.post(f"{AGENT}/seed-runs", json={"seed_ids": ["sd_book"]})
    until(lambda: run()["live_call_id"])
    live = run()
    assert live["running"] and live["call_id"] is None
    until(lambda: said(live["live_call_id"]))
    assert len(said(live["live_call_id"])) < 3 and run()["running"]
    until(lambda: not run()["running"])
    assert run()["call_id"] == live["live_call_id"] and run()["live_call_id"] is None
    assert said(live["live_call_id"]) == list(lines)


def test_notes_and_seeds_over_http(client):
    note = client.post(f"{AGENT}/notes", json={"title": "Email", "text": "We close at 5."}).json()
    assert client.get(f"{AGENT}/notes").json() == [{k: v for k, v in note.items() if k != "text"}]
    assert client.get(f"/api/notes/{note['id']}").json()["text"] == "We close at 5."
    assert client.post(f"{AGENT}/notes", json={"text": " "}).status_code == 422

    body = {"name": "N", "caller": "Dana.", "goal": "Book.", "expect": {"end_steps": ["step_d0c4047c"]}}
    seed = client.post(f"{AGENT}/seeds", json=body).json()
    assert seed["created_by"] == "user" and seed["id"] in [x["id"] for x in client.get(f"{AGENT}/seeds").json()]
    assert client.delete(f"/api/seeds/{seed['id']}").status_code == 204
    for wrong in (
        {"expect": {"end_steps": ["step_a0f7e779"]}},
        {"record_id": "nope"},
        {"expect": {"nope": 1}},
        {"name": ""},
    ):
        assert client.post(f"{AGENT}/seeds", json={**body, **wrong}).status_code == 422, wrong


def test_a_test_call_on_a_proposal_runs_on_the_draft_as_it_is_now(client):
    pid = make()
    edit(
        client, lambda c: step(c, "emergency")["task_messages"][0].update(content="Tell them to hang up and dial 911.")
    )
    prepared = prepare_call({"agent_id": CLINIC, "proposal_id": pid})
    assert prepared.config.to_dict() == client.get(f"/api/proposals/{pid}").json()["config"]
    assert prepared.config.node("emergency").task_messages[0].content == "Tell them to hang up and dial 911."
