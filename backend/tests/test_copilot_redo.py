"""The copilot on a frozen draft, and redoing a proposal: what the turn is told, and what takes the old one's place."""

import asyncio
import time

import pytest
from pydantic import TypeAdapter

from app import store, tasks
from app.db import session_scope
from copilot import chats, gate, proposals, stream
from copilot.ops import GraphOp, RuleOp
from copilot.runtime import Ended, Usage
from copilot.tools import Toolbox
from harness.seeds import SeedSpec
from tests.helpers import fake_seed_calls
from tests.test_proposals import AGENT, CLINIC, MOVE_FIX, MOVE_RULE, check, edit, look, retarget, step

TEXTS = {"title": "T", "effect": "E", "trade_off": "O"}


@pytest.fixture
def calls(client, monkeypatch):
    monkeypatch.setattr(chats, "_live", {})
    monkeypatch.setattr(stream, "_channels", {})
    return fake_seed_calls(monkeypatch, CLINIC)


def graph(*ops):
    return TypeAdapter(list[GraphOp]).validate_python(list(ops))


def rules(*ops):
    return TypeAdapter(list[RuleOp]).validate_python(list(ops))


async def settle():
    while tasks.running("gate"):
        await asyncio.wait(tasks.running("gate"))


def run(coro):
    async def both():
        result = await coro
        await settle()
        return result

    return asyncio.run(both())


def fix(box, ops=MOVE_FIX, **kw) -> str:
    out = run(
        box.propose_change(**TEXTS, ops=graph(*ops), target_callers=["sd_move"], target_rules=[], evidence=[], **kw)
    )
    return out.refs["proposal_id"]


def rule(box) -> str:
    ops = rules({"op": "add_rule", "rule": MOVE_RULE})
    return run(box.propose_rules(**TEXTS, ops=ops, evidence=[])).refs["proposal_id"]


def test_the_copilot_works_on_the_draft_as_it_was_when_its_turn_began(client, calls):
    box = Toolbox(CLINIC, "chat")
    edit(client, lambda c: step(c, "pick_slot")["task_messages"][0].update(content="Edited during the turn."))
    assert "Edited during the turn." not in run(box.read_step("pick_slot")).text
    pid = fix(box)
    p = look(client, pid)
    # Made on what the copilot saw, and shown on the draft with the edit in it.
    assert (p["base_revision"], p["state"], p["clashes"]) == (1, "ready", [])
    assert "Edited during the turn." in str(step(p["config"], "pick_slot"))
    assert "Edited during the turn." in run(Toolbox(CLINIC, "chat").read_step("pick_slot")).text


def test_a_redo_takes_the_place_of_the_old_one_and_names_edits_it_changes(client, calls):
    first = Toolbox(CLINIC, "chat")
    old_rule = rule(first)
    old = fix(first, depends_on=old_rule)
    edit(client, retarget)
    assert look(client, old)["clashes"]

    redo = Toolbox(CLINIC, "chat", about=old)
    new = fix(redo, depends_on=old_rule)  # goes over the arrow they just moved
    p = look(client, new)
    assert (p["clashes"], p["state"]) == ([], "ready")
    assert p["changes_your_edits"] == [
        {
            "kind": "transition",
            "id": "tr_e1bc064b",
            "name": "appointment_found",
            "field": "target",
            "text": "This changes where appointment_found goes, which you just edited.",
        }
    ]
    gone = look(client, old)
    assert (gone["state"], gone["replaced_by"]) == ("replaced", new)
    assert look(client, old_rule)["state"] == "ready"  # still the rule the new one was made for
    r = client.post(f"/api/proposals/{old}/apply")
    assert r.status_code == 409 and "replaced" in r.json()["detail"]["message"]
    # A second new one stands beside the first.
    beside = fix(redo, [{"op": "set_guard", "transition": "day_preferred", "text": "A day."}])
    assert look(client, new)["state"] == "ready" and look(client, beside)["changes_your_edits"] == []

    # The pair goes in together, though the rule was made on an older draft.
    r = client.post(f"/api/proposals/{new}/apply", json={"accept": ["calls_not_run"]})
    assert r.status_code == 200 and r.json()["applied"] == [old_rule, new]


def test_a_redo_with_a_new_rule_replaces_that_too(client, calls):
    first = Toolbox(CLINIC, "chat")
    old_rule = rule(first)
    old = fix(first, depends_on=old_rule)
    redo = Toolbox(CLINIC, "chat", about=old)
    new_rule = rule(redo)
    assert look(client, old_rule)["replaced_by"] == new_rule and look(client, old)["state"] == "ready"
    fix(redo, depends_on=new_rule)
    assert look(client, old)["state"] == "replaced"


def test_what_the_turn_is_told(client, calls, monkeypatch):
    turns = []

    class Listen:
        async def run(self, turn):
            turns.append(turn)
            yield Ended("done", [], Usage())

    monkeypatch.setattr(chats, "_runtime", Listen())
    calls.bad[("sd_move", "after")] = 1
    old = fix(Toolbox(CLINIC, "chat"))
    check(old)
    edit(client, retarget)
    chat = client.post(f"{AGENT}/chats", json={}).json()["id"]
    body = {"text": "Redo this on my current draft.", "proposal_id": old}
    assert client.post(f"/api/chats/{chat}/messages", json=body).status_code == 202
    for _ in range(100):
        if turns:
            break
        time.sleep(0.01)
    turn = turns[0]
    assert turn.prompt == body["text"]
    for part in (
        f"[{old}]",
        "redo-a-proposal",
        "retarget_transition",
        "Test calls: failed. 'Moves an appointment' went well in 2 of 3 calls",
        "failed with it. Read these calls:",
        "The user changed where appointment_found goes. Now: pick_slot",
        "Where that clashes with your ops:",
    ):
        assert part in turn.context, part
    items = client.get(f"/api/chats/{chat}").json()["items"]
    assert items[0]["proposal_id"] == old and items[0]["text"] == body["text"]

    client.post(f"/api/proposals/{old}/discard")
    r = client.post(f"/api/chats/{chat}/messages", json=body)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_ready"
    r = client.post(f"/api/chats/{chat}/messages", json={"text": "x", "proposal_id": "nope"})
    assert r.status_code == 404


def test_a_replaced_one_stays_replaced_when_its_calls_end_later(client, calls):
    with session_scope() as s:
        row = proposals.create(s, CLINIC, kind="graph", ops=MOVE_FIX, title="T", seed_ids=["sd_move"])
        proposals.finish(s, row.id)
        proposals.begin_calls(s, row.id)
        proposals.replace(s, row.id, "p_new")
    asyncio.run(gate.run(row.id))
    p = look(client, row.id)
    assert (p["state"], p["replaced_by"]) == ("replaced", "p_new")


def test_three_rehearsals_a_turn_and_they_count_for_the_test(client, calls, monkeypatch):
    monkeypatch.setattr("copilot.tools.MAX_REHEARSALS", 3)  # `calls` lifts it for the recorded runs
    box = Toolbox(CLINIC, "chat")
    tools = {t.__name__: t for t in box.tools()}  # as the model gets them: ids stay the same through the turn
    out = run(tools["simulate"](saved_callers=["sd_move"], ops=graph(*MOVE_FIX), runs=2))
    assert out.summary == "2 of 2 calls went well"
    out = run(tools["simulate"](saved_callers=["sd_book", "sd_cancel"], ops=graph(*MOVE_FIX)))
    assert not out.ok and "needs 2 new calls and you have 1 of 3 left" in out.text
    # What a saved caller already did on the same agent costs nothing.
    assert run(tools["simulate"](saved_callers=["sd_move"], ops=graph(*MOVE_FIX), runs=2)).ok
    assert len(calls.made) == 2
    kw = {**TEXTS, "target_callers": ["sd_move"], "target_rules": [], "evidence": []}
    pid = run(tools["propose_change"](ops=graph(*MOVE_FIX), **kw)).refs["proposal_id"]
    assert look(client, pid)["estimate"]["calls"] == 7  # nine, less the two it rehearsed
    after = next(x for x in check(pid)["gate"]["seeds"] if x["seed_id"] == "sd_move")["after"]
    assert [c["rehearsal"] for c in after["calls"]] == [True, True, False]


def test_the_copilot_is_told_at_once_when_the_graph_check_fails(client, calls):
    ops = graph({"op": "set_requires", "transition": "identity_verified", "tools": []})
    kw = {**TEXTS, "target_callers": ["sd_move"], "target_rules": [], "evidence": []}
    out = run(Toolbox(CLINIC, "chat").propose_change(ops=ops, **kw))
    assert "graph check FAILED" in out.text and "was enforced and no longer is" in out.text


def test_a_simulated_caller_may_expect_a_step_the_change_adds(client, calls):
    caller = {"name": "N", "caller": "Dana.", "goal": "Nothing.", "expect": {"end_steps": ["all_done"]}}
    ops = graph(
        {"op": "add_step", "name": "all_done", "instructions": "Bye.", "end": True},
        {"op": "add_transition", "step": "ask_intent", "name": "nothing", "guard": "Nothing.", "target": "all_done"},
    )
    out = run(Toolbox(CLINIC, "chat").simulate(new_callers=[SeedSpec.model_validate(caller)], ops=ops))
    assert out.summary == "1 of 1 calls went well"
    with pytest.raises(Exception, match="is not the id of an end step"):
        run(Toolbox(CLINIC, "chat").simulate(new_callers=[SeedSpec.model_validate(caller)]))


# ---- a check that names what only the change adds ------------------------------------------------

LATE = {  # as the copilot wrote one: it names a transition of its own change
    "id": "rule_late",
    "guideline_id": "gl_move",
    "text": "Leave the moving step at most once.",
    "type": "max_retries",
    "a": [{"kind": "transition", "ref": "tr_moved_late"}],
    "max": 1,
}
LATE_FIX = [{**op, "id": "tr_moved_late"} if op.get("name") == "moved" else op for op in MOVE_FIX]
CHECK = {
    "title": "Once",
    "effect": "E",
    "trade_off": "T",
    "ops": rules({"op": "add_rule", "rule": LATE}),
    "evidence": [],
}
CHANGE = {**TEXTS, "target_callers": ["sd_move"], "target_rules": [], "evidence": [], "ops": graph(*LATE_FIX)}


def propose_both(chat: str, order: str) -> tuple[str, str]:
    """(the check, the change), proposed in that order."""
    box, made = Toolbox(CLINIC, chat), {}
    for what in order.split():
        propose, kw = (box.propose_rules, CHECK) if what == "check" else (box.propose_change, CHANGE)
        made[what] = run(propose(**kw)).refs["proposal_id"]
    return made["check"], made["change"]


@pytest.mark.parametrize("order", ["check change", "change check"])
def test_a_check_and_the_change_it_names_go_in_and_out_together(client, calls, order):
    before = client.get(f"/api/agents/{CLINIC}").json()["draft"]["config"]
    check_id, change_id = propose_both("chat", order)
    change, check_ = look(client, change_id), look(client, check_id)
    assert change["depends_on"] == check_id and change["keeps"]["checks"] == [LATE["text"]]
    mine = next(r for r in change["gate"]["rules"] if r["rule_id"] == "rule_late")
    assert mine["target"] and change["gate"]["graph"] == "passed"
    # The check's own card is about the agent with the change in it, and doesn't go in alone.
    assert (check_["needs_proposal"], check_["gate"]["graph"], check_["gate"]["reasons"]) == (change_id, "passed", [])
    r = client.post(f"/api/proposals/{check_id}/apply", json={"accept": ["graph_failed"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "needs_proposal"
    assert r.json()["detail"]["proposal_id"] == change_id
    told = [e["proposal"] for e in stream._channels[CLINIC].recent if e["type"] == "proposal.updated"]
    assert next(p for p in reversed(told) if p["id"] == check_id)["needs_proposal"] == change_id

    r = client.post(f"/api/proposals/{change_id}/apply", json={"accept": ["calls_not_run"]})
    assert r.status_code == 200 and sorted(r.json()["applied"]) == sorted([check_id, change_id])
    assert look(client, check_id)["state"] == "applied"
    with session_scope() as s:  # Undo takes both out
        store.save_draft(s, CLINIC, before)
        assert "rule_late" not in str(store.config_at(s, CLINIC, "draft"))


def test_a_check_whose_change_was_discarded_says_so(client, calls):
    check_id, change_id = propose_both("chat", "check change")
    client.post(f"/api/proposals/{change_id}/discard")
    told = [e["proposal"] for e in stream._channels[CLINIC].recent if e["type"] == "proposal.updated"]
    for p in (look(client, check_id), told[-1]):
        assert (p["id"], p["needs_proposal"], p["gate"]["graph"]) == (check_id, None, "failed")
        assert p["gate"]["reasons"][0]["text"] == (
            f"'{LATE['text']}' can't be checked. It was made for '{TEXTS['title']}', which isn't in your draft."
        )


def test_a_check_left_out_can_go_in_after_its_change(client, calls):
    check_id, change_id = propose_both("chat", "check change")
    client.post(f"/api/proposals/{change_id}/apply", json={"accept": ["calls_not_run"], "keep": False})
    p = look(client, check_id)
    assert (p["state"], p["needs_proposal"], p["gate"]["graph"]) == ("ready", None, "passed")
    assert client.post(f"/api/proposals/{check_id}/apply").status_code == 200


def test_what_does_not_belong_together_stays_apart(client, calls):
    box = Toolbox(CLINIC, "chat")
    kw = {**CHECK, "ops": rules({"op": "add_rule", "rule": MOVE_RULE})}  # names nothing new
    check_id = run(box.propose_rules(**kw)).refs["proposal_id"]
    change_id = run(box.propose_change(**CHANGE)).refs["proposal_id"]
    assert look(client, change_id)["depends_on"] is None and look(client, check_id)["needs_proposal"] is None
