"""The one tool that proposes: any part of the agent, its checks answered before anybody sees it, and one open
proposal per chat. And the way back: read_versions and propose_restore."""

import json

import pytest
from pydantic import TypeAdapter

from agent_builder.schema import AgentConfig, voice_name
from app import store
from app.db import session_scope
from copilot import chats, context, proposals, stream, tools
from copilot.ops import AnyOp
from copilot.tools import Toolbox
from tests.helpers import fake_seed_calls
from tests.test_copilot_redo import run
from tests.test_proposals import AGENT, CLINIC, MOVE_FIX, MOVE_RULE, edit, look, make, step

TEXTS = {"title": "Move appointments in one go", "why": "W", "risk": "R", "aim": "Moves end with one appointment."}
BREAKS = {"op": "set_requires", "transition": "identity_verified", "tools": []}
VOICE = {"op": "set_voice", "voice": "Adam"}


@pytest.fixture
def calls(client, monkeypatch):
    monkeypatch.setattr(chats, "_live", {})
    monkeypatch.setattr(stream, "_channels", {})
    return fake_seed_calls(monkeypatch, CLINIC)


def ops(*items):
    return TypeAdapter(list[AnyOp]).validate_python(list(items))


def propose(box, *items, **kw):
    return run(box.propose(**{**TEXTS, "ops": ops(*items), "target_callers": ["sd_move"], **kw}))


def listed(client) -> list[dict]:
    return client.get(f"{AGENT}/proposals").json()


def test_a_live_model_gets_one_tool_to_propose_with(client):
    names = [t.__name__ for t in Toolbox(CLINIC).tools()]
    assert [n for n in names if "propose" in n or "build" in n] == ["propose", "propose_restore"]
    assert all(hasattr(Toolbox, n) for n in tools.OLD)
    with session_scope() as s:
        told = context.instructions(s, CLINIC)
    assert not [n for n in tools.OLD if n in told]


def test_a_change_with_its_rule_and_its_voice_is_one_proposal(client, calls):
    out = propose(Toolbox(CLINIC, "chat"), *MOVE_FIX, {"op": "add_rule", "rule": MOVE_RULE}, VOICE)
    assert out.ok and "graph check passed" in out.text
    p = look(client, out.refs["proposal_id"])
    assert (p["kind"], p["state"], p["title"], p["trade_off"]) == ("change", "ready", TEXTS["title"], "R")
    assert {"kind": "setting", "id": "voice_id"}.items() <= next(
        r.items() for r in p["edits"]["agent"] if r["kind"] == "setting"
    )
    assert p["edits"]["guidelines"][0]["checks"][0]["change"] == "added" and p["estimate"]
    r = client.post(f"/api/proposals/{p['id']}/apply", json={"accept": ["calls_not_run"]}).json()
    assert (r["version"]["message"], r["version"]["author"]) == (TEXTS["title"], "copilot")


def test_what_fails_comes_back_twice_and_is_shown_the_third_time(client, calls):
    box = Toolbox(CLINIC, "chat")
    for _ in range(2):
        out = propose(box, BREAKS)
        assert not out.ok and out.text.startswith("Not shown yet. Fix it and propose again.\n- ")
        assert "was enforced and no longer is" in out.text and listed(client) == []
    out = propose(box, BREAKS)
    assert "graph check FAILED" in out.text
    (p,) = listed(client)
    assert (p["state"], p["gate"]["graph"]) == ("ready", "failed")
    # A new turn starts counting again.
    assert not propose(Toolbox(CLINIC, "chat"), BREAKS).ok


def test_a_failed_one_leaves_the_open_proposal_alone(client, calls):
    old = propose(Toolbox(CLINIC, "chat"), *MOVE_FIX).refs["proposal_id"]
    box = Toolbox(CLINIC, "chat", about=old)
    propose(box, BREAKS)
    assert look(client, old)["state"] == "ready"


def test_a_new_one_takes_the_place_of_the_open_one_of_its_chat(client, calls):
    old = propose(Toolbox(CLINIC, "chat"), *MOVE_FIX).refs["proposal_id"]
    elsewhere = propose(Toolbox(CLINIC, "other"), VOICE).refs["proposal_id"]
    new = propose(Toolbox(CLINIC, "chat"), VOICE).refs["proposal_id"]
    assert (look(client, old)["state"], look(client, old)["replaced_by"]) == ("replaced", new)
    assert look(client, elsewhere)["state"] == look(client, new)["state"] == "ready"


def test_a_redo_from_another_chat_replaces_the_one_it_is_about(client, calls):
    old = make("graph")
    new = propose(Toolbox(CLINIC, "chat", about=old), VOICE).refs["proposal_id"]
    assert look(client, old)["replaced_by"] == new


def test_it_grows_in_parts(client, calls):
    box = Toolbox(CLINIC, "chat")
    pid = propose(box, *MOVE_FIX[:2], finished=False, target_callers=None).refs["proposal_id"]
    assert look(client, pid)["state"] == "building"
    # A last part that breaks something is not in it.
    out = propose(box, BREAKS, continue_proposal=pid)
    assert out.text.startswith("Not shown yet") and len(look(client, pid)["ops"]) == 2
    out = propose(box, *MOVE_FIX[2:], continue_proposal=pid, title="Move in one go")
    p = look(client, pid)
    assert out.ok and (p["state"], p["title"], p["seed_ids"]) == ("ready", "Move in one go", ["sd_move"])
    assert len(p["ops"]) == len(MOVE_FIX)


def test_what_it_needs_goes_by_what_it_edits(client, calls):
    box = Toolbox(CLINIC, "chat")
    with pytest.raises(Exception, match="at least one saved caller"):
        propose(box, *MOVE_FIX, target_callers=None)
    with pytest.raises(Exception, match="at most 60"):
        propose(box, VOICE, title="x" * 61)
    with pytest.raises(Exception, match="what callers get"):
        propose(box, *MOVE_FIX, aim="")
    assert propose(box, VOICE, target_callers=None, aim="").ok
    line = {"op": "set_guideline", "guideline": "gl_move", "text": "Move it in one go."}
    p = look(client, propose(box, line, target_callers=None).refs["proposal_id"])
    assert p["estimate"] is None and p["edits"]["agent"] == []


def test_a_removed_end_step_names_the_callers_who_expect_it(client, calls):
    box = Toolbox(CLINIC, "chat")
    gone = {"op": "remove_step", "step": "confirm", "callers_go_to": "transfer"}
    for _ in range(3):  # checks need it, so it is shown the third time
        out = propose(box, gone)
    (p,) = listed(client)
    assert p["broken_callers"] and all(f"'{c['name']}'" in out.text for c in p["broken_callers"])


def test_going_back_comes_as_a_card(client, calls):
    first = client.get(AGENT).json()["draft"]["config"]
    edit(client, lambda c: step(c, "pick_slot")["task_messages"][0].update(content="Shorter."))
    assert client.post(f"{AGENT}/versions", json={"message": "Shorter offer"}).status_code in (200, 201)
    box = Toolbox(CLINIC, "chat")
    text = run(box.read_versions()).text
    assert text.startswith("Version 2, ") and "by the engineer: Shorter offer\n- changed step pick_slot (" in text
    one = run(box.read_versions(2)).text
    assert "Instructions, after: Shorter." in one and "Version 1" not in one

    out = run(box.propose_restore(1, "They want the longer offer back."))
    p = look(client, out.refs["proposal_id"])
    assert (p["kind"], p["title"], p["restores"]) == ("restore", "Back to v1", 1)
    r = client.post(f"/api/proposals/{p['id']}/apply", json={"accept": ["calls_not_run", "graph_failed"]})
    assert r.status_code == 200 and r.json()["draft"]["config"] == first
    assert "by you: Back to v1" in run(Toolbox(CLINIC, "chat").read_versions(3)).text


def test_it_cannot_go_back_to_nowhere(client, calls):
    guarded = {t.__name__: t for t in Toolbox(CLINIC, "chat").tools()}
    for number, why in ((9, "no version 9"), (1, "already is version 1")):
        out = run(guarded["propose_restore"](number, "W"))
        assert not out.ok and why in out.text
    assert listed(client) == []


def test_it_sees_the_settings_by_name(client):
    with session_scope() as s:
        for agent in (CLINIC, "claim_status_caller"):
            config = AgentConfig.from_dict(store.get_draft(s, agent).config)
            told = context.summary(s, agent)
            assert f"Voice: {voice_name(config.voice_id)}. There are: Matilda (warm), Adam (calm)" in told
            assert f"Model that plays the agent: {config.model}." in told and config.persona in told
            assert all(f"{{{{{i.name}}}}} {i.label}" in told for i in config.inputs)
            assert ("Inputs, known" in told) == (config.direction == "outgoing")
            assert config.voice_id not in told


def test_a_redo_knows_why_the_old_one_was_made(client, calls):
    pid = propose(Toolbox(CLINIC, "chat"), *MOVE_FIX, why="Old ones stayed booked.").refs["proposal_id"]
    with session_scope() as s:
        told = context.about_proposal(s, proposals.get(s, pid), proposals.Frozen.now(s, CLINIC))
    assert "What it was for: Old ones stayed booked." in told and json.dumps("find_new_day") in told
