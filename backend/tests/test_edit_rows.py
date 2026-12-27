"""The rows a card, a version and the draft show their edits as. Pure functions, no I/O."""

import copy

import pytest

from agent_builder import AgentConfig
from agent_builder.edit_rows import count, edit_rows, message_of
from copilot.edits import meet, touched
from copilot.ops import compile_ops
from tests.helpers import BASELINES, load


@pytest.fixture
def clinic() -> dict:
    return AgentConfig.from_dict(load(BASELINES / "clinic_scheduler.json")).to_dict()


def after(config, *ops) -> dict:
    return compile_ops(AgentConfig.from_dict(config), "change", list(ops)).config.to_dict()


def step(config, name) -> dict:
    return next(n for n in config["nodes"] if n["name"] == name)


def edge(config, name) -> dict:
    return next(e for n in config["nodes"] for e in n["edges"] if e["function"] == name)


def test_nothing_changed_and_layout_does_not_count(clinic):
    moved = copy.deepcopy(clinic)
    moved["meta"]["layout"] = {"x": 1}
    moved["nodes"][0]["meta"]["x"] = 1
    moved["nodes"][1]["edges"][0]["meta"]["x"] = 1
    moved["guidelines"][0]["meta"]["x"] = 1
    for edits in (edit_rows(clinic, clinic), edit_rows(clinic, moved)):
        assert edits == {"agent": [], "guidelines": []} and count(edits) == 0
    assert message_of(edits) == "Changed the layout"


def test_a_renamed_step_is_one_edit_and_the_arrows_to_it_none(clinic):
    (row,) = edit_rows(clinic, after(clinic, {"op": "rename_step", "step": "pick_slot", "name": "choose"}))["agent"]
    id_ = step(clinic, "pick_slot")["id"]
    assert row == {
        "kind": "step",
        "change": "changed",
        "id": id_,
        "name": "choose",
        "renamed_from": "pick_slot",
        "fields": [],
    }


def test_a_removed_step_takes_its_transitions_along_and_shows_where_callers_go(clinic):
    gone = step(clinic, "find_slots")
    done = after(clinic, {"op": "remove_step", "step": "find_slots", "callers_go_to": "transfer"})
    rows = edit_rows(clinic, done)["agent"]
    assert rows[-1] == {
        "kind": "step",
        "change": "removed",
        "id": gone["id"],
        "name": "find_slots",
        "renamed_from": None,
        "fields": [],
    }
    leading = [e["id"] for n in clinic["nodes"] for e in n["edges"] if e["target"] == "find_slots" and n is not gone]
    assert leading and [r["id"] for r in rows[:-1]] == leading
    transfer = step(clinic, "transfer")["id"]
    for row in rows[:-1]:
        assert row["change"] == "changed" and row["to"] == {"id": transfer, "name": "transfer"}
        assert row["was_to"] == {"id": gone["id"], "name": "find_slots", "removed": True} and row["fields"] == []


def test_every_kind_of_row_in_the_order_of_the_document(clinic):
    done = after(
        clinic,
        {"op": "set_voice", "voice": "Sarah"},
        {"op": "set_start", "step": "ask_intent"},
        {"op": "set_instructions", "step": "greeting", "text": "Say hi."},
        {"op": "set_requires", "transition": "slot_selected", "tools": ["book_appointment"]},
        {"op": "set_guard", "transition": "slot_selected", "text": "Booked."},
        {"op": "add_transition", "step": None, "name": "wrong", "guard": "Wrong number.", "target": "transfer"},
        {"op": "remove_transition", "transition": "verification_failed"},
    )
    rows = edit_rows(clinic, done)["agent"]
    assert [(r["kind"], r["change"], r.get("name") or r["label"]) for r in rows] == [
        ("setting", "changed", "Start step"),
        ("step", "changed", "greeting"),
        ("transition", "removed", "verification_failed"),
        ("transition", "changed", "slot_selected"),
        ("setting", "changed", "Voice"),
        ("transition", "added", "wrong"),
    ]
    start, greeting, _, slot, voice, wrong = rows
    assert (start["before"], start["after"]) == ("greeting", "ask_intent")
    assert (voice["id"], voice["before"], voice["after"]) == ("voice_id", "Matilda", "Sarah")
    assert greeting["fields"][0]["label"] == "Instructions" and greeting["fields"][0]["after"] == "Say hi."
    assert "was_to" not in slot and slot["from"]["name"] == "pick_slot"
    assert {f["field"]: f["after"] for f in slot["fields"]} == {
        "description": "Booked.",
        "requires": ["book_appointment"],
    }
    assert wrong["from"] is None and wrong["to"]["name"] == "transfer"


def test_guidelines_by_number_with_their_checks(clinic):
    lines = [g["id"] for g in clinic["guidelines"]]
    done = after(
        clinic,
        {"op": "add_guideline", "text": "Be brief."},
        {"op": "remove_guideline", "guideline": lines[1]},
        {"op": "set_guideline", "guideline": lines[0], "text": "Other words."},
        {"op": "remove_rule", "rule": "rule_booked"},
    )
    edits = edit_rows(clinic, done)
    assert edits["agent"] == []
    by = {r["id"]: r for r in edits["guidelines"]}
    first, second, booked, new = (by[i] for i in (lines[0], lines[1], "gl_booked", done["guidelines"][-1]["id"]))
    assert (first["number"], first["change"], first["after"]) == (1, "changed", "Other words.")
    assert (second["number"], second["change"], second["after"], second["checks"]) == (2, "removed", None, [])
    assert booked["before"] == booked["after"] and [c["change"] for c in booked["checks"]] == ["removed"]
    assert (new["change"], new["before"], new["number"]) == ("added", None, len(lines))
    numbers = [r["number"] for r in edits["guidelines"]]
    assert numbers == sorted(numbers) and len(numbers) == 4


def test_the_message_names_two_edits_and_counts_the_rest(clinic):
    ops = [
        {"op": "set_instructions", "step": "greeting", "text": "Say hi."},
        {"op": "rename_step", "step": "pick_slot", "name": "choose"},
        {"op": "set_voice", "voice": "Adam"},
        {"op": "add_guideline", "text": "Be brief."},
    ]

    def message(n):
        return message_of(edit_rows(clinic, after(clinic, *ops[:n])))

    assert message(1) == "Changed the instructions of Greeting"
    assert message(2) == "Changed the instructions of Greeting and renamed Pick slot"
    assert message(3) == "Changed the instructions of Greeting, renamed Pick slot and 1 more edit"
    assert message(4).endswith("renamed Pick slot and 2 more edits")


def test_edits_of_inputs_are_found_and_can_clash():
    agent = AgentConfig.from_dict(load(BASELINES / "appointment_reminder.json")).to_dict()
    name = agent["inputs"][0]["name"]
    mine = after(agent, {"op": "set_input", "name": name, "label": "Mine"})
    theirs = after(agent, {"op": "set_input", "name": name, "label": "Theirs"})
    (row,) = edit_rows(agent, mine)["agent"]
    assert (row["kind"], row["id"], row["name"]) == ("input", name, "Mine") and row["fields"][0]["after"] == "Mine"
    assert touched(agent, mine)[("input", name, "label")].value == "Mine"
    (clash,) = meet(touched(agent, mine), touched(agent, theirs))[:1]
    assert (clash["kind"], clash["id"], clash["text"]) == ("input", name, f"You also changed the input {name}.")
    more = after(agent, {"op": "add_input", "name": "ward", "label": "Ward"})
    assert [(r["change"], r["name"]) for r in edit_rows(agent, more)["agent"]] == [("added", "Ward")]
    assert ("input", "ward", "*") in touched(agent, more)


def test_a_model_is_named_as_the_settings_name_it(clinic):
    row = edit_rows({**clinic, "model": "gpt-6.1-terra"}, {**clinic, "model": "gpt-6-luna"})["agent"][0]
    assert (row["label"], row["before"], row["after"]) == ("Model", "GPT-6.1 Terra", "GPT-6 Luna")
