"""Two recorded copilot runs on the moved-appointment problem, replayed: the model's answers are fixed, and
the tools, rules, proposals, checks and apply run for real on the tests' own stored calls. The simulated callers are faked."""

import asyncio
import json
from pathlib import Path

import pytest

from agent_builder.rules import check_graph
from agent_builder.schema import AgentConfig
from app import store, tasks
from app.db import init_db, session_scope
from app.rule_checks import guideline_lines
from app.seed import ensure_seeded
from copilot import chats, proposals, stream
from tests.helpers import fake_seed_calls, import_calls
from tests.replay import replay_runtime

FOLDER = Path(__file__).parent / "recordings"
FIXES = [FOLDER / "call-099.json", FOLDER / "moved-appointments.json"]
CLINIC = "clinic_scheduler"


@pytest.fixture
def clinic(tmp_db, monkeypatch):
    monkeypatch.setattr(stream, "_channels", {})
    init_db()
    ensure_seeded()
    import_calls(monkeypatch)
    calls = fake_seed_calls(monkeypatch, CLINIC)
    calls.bad[("sd_move", "before")] = 2
    return calls


async def settled():
    for kind in ("copilot", "gate"):
        while tasks.running(kind):
            await asyncio.wait_for(asyncio.wait(tasks.running(kind)), 60)


@pytest.mark.parametrize("path", FIXES, ids=lambda p: p.stem)
async def test_from_a_question_to_an_applied_fix(clinic, monkeypatch, path):
    recorded = json.loads(path.read_text())
    monkeypatch.setattr(chats, "_runtime", replay_runtime(recorded))
    chat_id = chats.create(CLINIC)["id"]
    chats.send(chat_id, recorded[0]["parts"][0]["content"])
    await settled()

    chat = chats.detail(chat_id)
    used = [i for i in chat["items"] if i["type"] == "tool"]
    asked = [p["tool_name"] for m in recorded for p in m["parts"] if p["part_kind"] == "tool-call"]
    assert chat["chat"]["run"]["status"] == "done"
    assert sorted(i["tool"] for i in used) == sorted(asked)
    # What worked then works now, and the odd "not done" is the same one.
    refused = [
        p["tool_name"]
        for m in recorded
        for p in m["parts"]
        if p["part_kind"] == "tool-return" and p["content"].startswith("Not done")
    ]
    assert [i["tool"] for i in used if i["status"] == "failed"] == refused, [i["output"] for i in used]

    rule, fix = sorted(chat["proposals"], key=lambda p: p["kind"], reverse=True)
    assert (rule["kind"], fix["kind"], fix["depends_on"]) == ("rules", "graph", rule["id"])
    assert (rule["state"], fix["state"]) == ("ready", "ready"), fix["gate"]["reasons"]
    target = next(r for r in fix["gate"]["rules"] if r["target"])
    assert (target["before"]["status"], target["after"]["status"]) == ("not_enforced", "enforced")
    # The rule finds the calls that told a caller it was done; the example call is one of them.
    found = fix["gate"]["stored_calls"][0]
    assert found["violated"] in (3, 6) and "clinic_scheduler-099" in found["call_ids"]

    with session_scope() as s:
        proposals.apply(s, fix["id"], accept=["calls_not_run"])
    with session_scope() as s:
        config = AgentConfig.from_dict(store.get_draft(s, CLINIC).config)
    rule = next(r for r in config.rules if r.id == target["rule_id"])
    assert check_graph(rule, config).status == "enforced"


async def test_the_copilot_works_around_an_edit_that_clashes(clinic, monkeypatch):
    """The user moves the very arrow the fix needs. Asked to redo it, the copilot leaves the arrow where they put it."""
    recorded = json.loads((FOLDER / "redo-after-edit.json").read_text())
    monkeypatch.setattr(chats, "_runtime", replay_runtime(recorded))
    chat_id = chats.create(CLINIC)["id"]
    chats.send(chat_id, recorded[0]["parts"][0]["content"])
    await settled()
    rule, old = sorted(chats.detail(chat_id)["proposals"], key=lambda p: p["kind"], reverse=True)
    assert old["state"] == "ready" and old["clashes"] == []

    def arrow(config):
        step = next(n for n in config["nodes"] if n["name"] == "find_existing_for_reschedule")
        return next(e for e in step["edges"] if e["function"] == "appointment_found")

    with session_scope() as s:
        config = store.config_at(s, CLINIC, "draft")
        arrow(config)["target"] = "pick_slot"
        store.save_draft(s, CLINIC, config)
        assert [c["name"] for c in proposals.as_dict(s, proposals.get(s, old["id"]))["clashes"]] == [
            "appointment_found"
        ]

    monkeypatch.setattr(chats, "_runtime", replay_runtime(recorded, turn=2))
    chats.send(chat_id, "Redo this on my current draft.", proposal_id=old["id"])
    await settled()
    after = {p["id"]: p for p in chats.detail(chat_id)["proposals"]}
    new = after[after[old["id"]]["replaced_by"]]
    assert after[old["id"]]["state"] == "replaced"
    assert (new["state"], new["clashes"], new["changes_your_edits"]) == ("ready", [], []), new["gate"]["reasons"]
    assert next(r for r in new["gate"]["rules"] if r["target"])["after"]["status"] == "enforced"
    with session_scope() as s:
        proposals.apply(s, new["id"], accept=["calls_not_run"])
        assert arrow(store.config_at(s, CLINIC, "draft"))["target"] == "pick_slot"
        assert proposals.get(s, rule["id"]).state == "applied"


async def test_an_agent_is_built_from_messy_notes(clinic, monkeypatch):
    """The recorded build: it asks the one thing the notes leave open, takes the answer, and finishes."""
    recorded = json.loads((FOLDER / "build-cedar-grove.json").read_text())
    asked = [p["content"] for m in recorded for p in m["parts"] if p["part_kind"] == "user-prompt"]
    with session_scope() as s:
        agent_id = store.create_agent(s, AgentConfig(name="Untitled agent")).id
        folder = Path(__file__).parents[2] / "data" / "clinic-notes" / "cedar-grove"
        notes = [store.add_note(s, agent_id, title=f.stem, text=f.read_text()).id for f in sorted(folder.glob("*.txt"))]
    calls = fake_seed_calls(monkeypatch, agent_id)
    chat_id = chats.create(agent_id)["id"]

    monkeypatch.setattr(chats, "_runtime", replay_runtime(recorded))
    chats.send(chat_id, asked[0], note_ids=notes)
    await settled()
    d = chats.detail(chat_id)
    question = d["items"][-1]["text"].strip().splitlines()
    assert "cancel" in d["items"][-1]["text"] and question[-2].startswith("1. ") and question[-1].startswith("2. ")
    assert [p["state"] for p in d["proposals"]] == ["building"] and calls.made == []

    monkeypatch.setattr(chats, "_runtime", replay_runtime(recorded, turn=2))
    chats.send(chat_id, asked[1])
    await settled()
    (built,) = chats.detail(chat_id)["proposals"]
    assert (built["kind"], built["state"]) == ("build", "ready"), built["gate"]["reasons"]
    assert {r["after"]["status"] for r in built["gate"]["rules"]} == {"enforced"} and len(built["gate"]["rules"]) >= 4
    with session_scope() as s:
        _, put, _ = proposals.apply(s, built["id"], accept=["calls_not_run"])
        assert put.version.number == 1  # it can take calls
    with session_scope() as s:
        lines = guideline_lines(s, agent_id)
        same_day = next(x for x in lines if "today" in x["text"])  # what the answer became
        assert same_day["covered"] and all(x["covered"] for x in lines), [x["text"] for x in lines if not x["covered"]]
