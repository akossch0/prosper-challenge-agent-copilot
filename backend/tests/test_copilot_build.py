"""Building an agent from a clinic's notes: one growing proposal, rules by a reader who hasn't seen the graph, and a
gate with nothing to compare to."""

import asyncio
import json
import re

import pytest
from pydantic import TypeAdapter

from app import store, tasks
from app.db import session_scope
from copilot import callers, chats, context, proposals, rule_ideas
from copilot.ops import AnyOp
from copilot.runtime import Usage
from copilot.skills import load_skills
from copilot.tools import OFFERED, Toolbox
from harness.seeds import SeedSpec
from tests.helpers import fake_seed_calls
from tests.test_copilot_redo import run
from tests.test_copilot_runtime import scripted
from tests.test_proposals import check

LINES = [
    {"op": "set_name", "text": "Cedar Grove Scheduler"},
    {"op": "add_guideline", "id": "gl_verify", "text": "Full name and date of birth before anything else."},
    {"op": "add_guideline", "id": "gl_book", "text": "Book appointments."},
    {"op": "add_guideline", "id": "gl_spanish", "text": "Spanish, some day."},
    {"op": "set_persona", "text": "You answer for Cedar Grove Family Practice.", "from_lines": ["gl_book"]},
]
GRAPH = [
    {
        "op": "add_step",
        "name": "verify",
        "instructions": "Ask who.",
        "tools": ["lookup_patient"],
        "from_lines": ["gl_verify"],
    },
    {"op": "add_step", "name": "book", "instructions": "Book.", "tools": ["find_open_slots", "book_appointment"]},
    {"op": "add_step", "name": "done", "instructions": "Bye.", "end": True},
    {
        "op": "add_transition",
        "step": "verify",
        "name": "verified",
        "guard": "Found.",
        "target": "book",
        "requires": ["lookup_patient"],
        "from_lines": ["gl_verify"],
    },
    {
        "op": "add_transition",
        "step": "book",
        "name": "booked",
        "guard": "Booked.",
        "target": "done",
        "requires": ["book_appointment"],
    },
]
# Steps by name: the ids are made when the ops are applied.
RULE = {
    "op": "add_rule",
    "rule": {
        "guideline_id": "gl_verify",
        "text": "Nobody gets to booking before we know who they are.",
        "type": "before",
        "a": [{"kind": "tool_ok", "ref": "lookup_patient"}],
        "b": [{"kind": "step", "ref": "book"}],
    },
}
CALLER = {
    "name": "Books",
    "caller": "Dana Reyes.",
    "goal": "Book.",
    "expect": {"end_steps": ["done"], "side_effects": {"appointment_booked": 1}},
}


def ops(*items):
    return TypeAdapter(list[AnyOp]).validate_python(list(items))


@pytest.fixture
def blank(client) -> str:
    return client.post("/api/agents", json={"mode": "blank"}).json()["agent"]["id"]


def idea(config):
    return rule_ideas.RuleIdeas(
        rules=[{"guideline_id": "gl_verify", "text": "T", "type": "before", "a": ["x"], "b": ["y"], "why": "privacy"}]
    )


def test_from_an_empty_agent_to_an_applied_first_draft(client, blank, monkeypatch):
    calls = fake_seed_calls(monkeypatch, blank)
    asked = []

    async def ask(instructions, prompt, shape):
        asked.append(prompt)
        return idea(None), Usage(100, 0, 10)

    box = Toolbox(blank, "chat", ask=ask)
    first = run(box.build_agent(ops(*LINES), title="First draft", effect="E", trade_off="O"))
    pid = first.refs["proposal_id"]
    assert "Not finished" in first.text and client.get(f"/api/proposals/{pid}").json()["state"] == "building"
    with pytest.raises(Exception, match="graph to the proposal first"):
        run(box.draft_rules_apart(pid))
    run(box.build_agent(ops(*GRAPH), continue_proposal=pid))

    # The second reader sees the lines and the tools, and nothing of the graph.
    out = run(box.draft_rules_apart(pid))
    assert '"privacy"' in out.text and box.asked[0].input_tokens == 100
    assert "Full name and date of birth" in asked[0] and "lookup_patient: succeeds when" in asked[0]
    assert "verified" not in asked[0] and "[gl_book]" in asked[0]

    checked = run(box.check_rule(TypeAdapter(AnyOp).validate_python(RULE).rule, in_proposal=pid))
    assert checked.summary == "Enforced"
    assert "Ask who." in run(box.read_step("verify", in_proposal=pid)).text
    seed = run(box.save_caller(SeedSpec.model_validate(CALLER), in_proposal=pid)).refs["seed_ids"][0]
    with pytest.raises(Exception, match="Name the saved callers"):
        run(box.build_agent(ops(RULE), continue_proposal=pid, finished=True))
    run(box.build_agent(ops(RULE), effect="Now.", continue_proposal=pid, target_callers=[seed], finished=True))

    p = client.get(f"/api/proposals/{pid}").json()
    assert (p["state"], p["gate"]["graph"], p["estimate"]["calls"]) == ("ready", "passed", 2) and calls.made == []
    assert p["keeps"]["callers"] == [x["name"] for x in p["new_callers"]] == ["Books"]
    check(pid)
    p = client.get(f"/api/proposals/{pid}").json()
    g = p["gate"]
    assert g["calls"] == "passed" and p["kind"] == "build" and p["problems"] == []
    assert (p["title"], p["effect"], p["trade_off"]) == ("First draft", "Now.", "O")  # what it says can grow too
    assert g["seeds"][0]["before"] is None and g["seeds"][0]["verdict"] == "passes" and g["reproduced"] is None
    assert {side for _, side in calls.made} == {"after"} and len(calls.made) == 2
    assert g["rules"][0]["before"] is None and g["rules"][0]["after"]["status"] == "enforced"

    assert client.post(f"/api/proposals/{pid}/apply").status_code == 200
    agent = client.get(f"/api/agents/{blank}").json()
    assert agent["agent"]["name"] == "Cedar Grove Scheduler" and agent["draft"]["config"]["initial_node"] == "verify"
    lines = {x["id"]: x for x in client.get(f"/api/agents/{blank}/guidelines").json()["lines"]}
    verify = lines["gl_verify"]
    assert verify["covered"] and len(verify["produced"]["step_ids"]) == len(verify["produced"]["transition_ids"]) == 1
    assert lines["gl_book"]["produced"]["persona"] is True and lines["gl_spanish"]["covered"] is False


def test_a_caller_is_in_the_list_at_once_only_when_it_was_asked_for(client, monkeypatch):
    told = []
    monkeypatch.setattr(callers.stream, "publish", lambda agent_id, kind, **data: told.append((kind, data)))
    box = Toolbox("clinic_scheduler", None)
    caller = {"name": "Wants a person", "caller": "Ann Bo.", "goal": "Talk to a person."}

    def saved(**how):
        seed_id = run(box.save_caller(SeedSpec.model_validate(caller), **how)).refs["seed_ids"][0]
        return seed_id in [x["id"] for x in client.get("/api/agents/clinic_scheduler/seeds").json()]

    assert not saved() and told == []
    assert saved(for_list=True) and [kind for kind, _ in told] == ["seed.updated"]


def test_a_first_draft_can_fail_and_still_be_applied(client, blank, monkeypatch):
    calls = fake_seed_calls(monkeypatch, blank)
    box = Toolbox(blank, "chat")
    pid = run(box.build_agent(ops(*LINES, *GRAPH), title="T")).refs["proposal_id"]
    seed = run(box.save_caller(SeedSpec.model_validate(CALLER), in_proposal=pid)).refs["seed_ids"][0]
    calls.bad[(seed, "after")] = 1
    run(box.build_agent(ops(RULE), continue_proposal=pid, target_callers=[seed], finished=True))
    p = check(pid)
    assert p["gate"]["calls"] == "failed" and p["gate"]["seeds"][0]["verdict"] == "fails"
    r = client.post(f"/api/proposals/{pid}/apply", json={"accept": ["calls_failed"]})
    assert r.status_code == 200 and r.json()["proposal"]["record"]["passed"] == 1


def test_only_an_empty_agent_is_built(client):
    box = Toolbox("clinic_scheduler", "chat")
    with pytest.raises(Exception, match="already has steps"):
        run(box.build_agent(ops(*LINES), title="T"))


def test_the_next_turn_goes_on_where_the_last_one_stopped(client, blank):
    chat = client.post(f"/api/agents/{blank}/chats", json={}).json()["id"]
    box = Toolbox(blank, chat)
    pid = run(box.build_agent(ops(*LINES, *GRAPH), title="First draft")).refs["proposal_id"]
    with session_scope() as s:
        text = context.summary(s, blank, chat)
        other = context.summary(s, blank, "another chat")
    assert f"What you are building, proposal [{pid}]" in text and "-> verified" in text and "Spanish, some day." in text
    assert "What you are building" not in other
    with session_scope() as s:
        assert proposals.get(s, pid).state == "building"


def test_notes_go_with_a_message(client, blank, monkeypatch):
    turns = []

    class Listen:
        async def run(self, turn):
            turns.append(turn)
            from copilot.runtime import Ended

            yield Ended("done", [], Usage())

    monkeypatch.setattr(chats, "_runtime", Listen())
    monkeypatch.setattr(chats, "_live", {})
    note = client.post(f"/api/agents/{blank}/notes", json={"title": "Email", "text": "We close at 5."}).json()
    chat = client.post(f"/api/agents/{blank}/chats", json={}).json()["id"]
    body = {"text": "Build it from this.", "note_ids": [note["id"]]}
    assert client.post(f"/api/chats/{chat}/messages", json=body).status_code == 202
    item = client.get(f"/api/chats/{chat}").json()["items"][0]
    assert [(n["id"], n["title"], "text" in n) for n in item["notes"]] == [(note["id"], "Email", False)]
    asyncio.run(asyncio.sleep(0.05))
    assert f"[{note['id']}] Email, 14 characters" in turns[0].context
    assert "We close at 5." in run(Toolbox(blank).read_notes()).text
    assert "Email, 14 characters" in turns[0].instructions
    chat = client.post("/api/agents/clinic_scheduler/chats", json={}).json()["id"]
    assert client.post(f"/api/chats/{chat}/messages", json=body).status_code == 404  # another agent's note
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "Hello"}).status_code == 202
    asyncio.run(asyncio.sleep(0.05))
    assert "## Raw notes\nNone." in turns[1].instructions  # so it doesn't go looking


def test_outgoing_agents_have_inputs(client):
    made = client.post("/api/agents", json={"mode": "blank", "direction": "outgoing"}).json()["agent"]["id"]
    box = Toolbox(made, "chat")
    pid = run(
        box.build_agent(ops({"op": "add_input", "name": "patient_name", "label": "Patient"}, *LINES), title="T")
    ).refs["proposal_id"]
    with session_scope() as s:
        assert proposals.get(s, pid).config["inputs"][0]["name"] == "patient_name"
        assert "[appointment-appt-5001]" in context.summary(s, made)
        assert store.get_draft(s, made).revision == 1
    incoming = client.post("/api/agents", json={"mode": "blank"}).json()["agent"]["id"]
    with pytest.raises(Exception, match="Only outgoing"):
        run(Toolbox(incoming, "c").build_agent(ops({"op": "add_input", "name": "x", "label": "X"}), title="T"))


def test_every_seeded_line_led_to_something(client):
    lines = client.get("/api/agents/clinic_scheduler/guidelines").json()["lines"]
    assert [x["id"] for x in lines if not x["covered"]] == []


# What the model would send when somebody starts by talking. It shows that the turns fit together: a question without
# notes, answers, then the build. Whether the real model follows the playbook takes a real run.
TALK = [
    ("I need an agent that books appointments for a dental clinic.", "What has to be known about a caller first?"),
    ("Full name and date of birth", "What happens to a caller it can't find?"),
]


def test_an_agent_starts_from_a_sentence(client, blank, monkeypatch):
    fake_seed_calls(monkeypatch, blank)
    monkeypatch.setattr(chats, "_live", {})
    build = [
        (
            "propose",
            json.dumps(
                {"ops": [*LINES[:3], *GRAPH], "title": "First draft", "why": "W", "risk": "R", "finished": False}
            ),
        ),
    ]
    runtime, seen = scripted(
        [("read_skill", '{"name": "start-by-talking"}')],
        f"It books appointments. {TALK[0][1]}\n\n1. Full name and date of birth\n2. No check needed",
        f"{TALK[1][1]}\n\n1. The front desk takes the call\n2. It says goodbye",
        [("read_skill", '{"name": "build-from-guidelines"}')],
        build,
        "The first draft books appointments. I left out the clinic's name.",
    )
    monkeypatch.setattr(chats, "_runtime", runtime)
    chat = client.post(f"/api/agents/{blank}/chats", json={}).json()["id"]

    def say(text):
        async def turn():
            chats.send(chat, text)
            while tasks.running("copilot"):
                await asyncio.wait(tasks.running("copilot"))

        asyncio.run(turn())
        return client.get(f"/api/chats/{chat}").json()

    for text, question in TALK:
        d = say(text)
        last = d["items"][-1]
        assert last["type"] == "text" and question in last["text"] and d["proposals"] == []
        assert d["chat"]["run"]["status"] == "done"
    d = say("The front desk takes the call")
    (draft,) = d["proposals"]
    assert (draft["kind"], draft["state"]) == ("change", "building") and not [
        i for i in d["items"] if i["type"] == "tool" and i["status"] == "failed"
    ]
    # The last turn still has the playbook and everything that was said.
    told = str(seen[-1])
    assert "Never invent a rule of the clinic" in told and all(text in told for text, _ in TALK)


def test_only_an_empty_agent_without_notes_is_started_by_talking(client, blank):
    def told(agent):
        with session_scope() as s:
            return "Load `start-by-talking` first" in context.summary(s, agent)

    assert told(blank) and not told("clinic_scheduler")
    other = client.post("/api/agents", json={"mode": "blank"}).json()["agent"]["id"]
    run(Toolbox(other, "chat").build_agent(ops(*LINES, *GRAPH), title="First draft"))
    assert not told(other)  # it goes on with the draft instead
    client.post(f"/api/agents/{blank}/notes", json={"title": "Email", "text": "We close at 5."})
    assert not told(blank)


def test_the_playbooks_name_each_other_and_real_tools():
    skills = load_skills()
    names = set(skills) | set(OFFERED)
    for skill in skills.values():
        for name in re.findall(r"[Ll]oad (?:the playbook )?`([a-z-]+)`", skill.text):
            assert name in names, (skill.name, name)
    assert "`distil-guidelines`" in skills["start-by-talking"].text
    # The UI makes it as "Untitled agent"; any other name is the user's.
    assert all("Untitled agent" in skills[n].text for n in ("start-by-talking", "build-from-guidelines"))
    assert "`start-by-talking`" in skills["build-from-guidelines"].text
