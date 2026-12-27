"""The versions that Apply, Undo and Restore make, and what every version says about itself."""

import json

import pytest

from agent_builder.schema import DEFAULT_VOICE_ID, VOICES
from app import store
from app.db import session_scope
from app.models import AgentVersion, Proposal, ProposalVersion, VersionAuthor, VersionNote
from copilot import gate, proposals, stream
from copilot.ops import OpError
from tests.test_proposals import AGENT, CLINIC, MOVE_FIX, apply, calls, draft, edit, make, refused, step  # noqa: F401

GREET = [{"op": "set_instructions", "step": "greeting", "text": "Say hi."}]
LINE = [{"op": "add_guideline", "text": "Be brief."}]
SEEN = {"accept": ["graph_failed", "calls_not_run"]}


def change(*ops, title="Greet shorter", **kw) -> str:
    pid = make("change", list(ops), **kw)
    with session_scope() as s:
        s.get(Proposal, pid).title = title
    return pid


def restore(number: int) -> str:
    with session_scope() as s:
        ops = [{"version": number}]
        row = proposals.create(s, CLINIC, kind="restore", ops=ops, title=f"Back to v{number}")
        return proposals.finish(s, row.id).id


def listed(client) -> list[tuple]:
    return [(v["number"], v["message"], v["author"]) for v in client.get(f"{AGENT}/versions").json()]


def look(client, pid) -> dict:
    return client.get(f"/api/proposals/{pid}").json()


def persona(client, text) -> None:
    edit(client, lambda c: c.update(persona=text))


def break_it(config) -> None:
    step(config, "greeting")["edges"][0]["target"] = "nowhere"


# ---- apply ---------------------------------------------------------------------------------


def test_apply_makes_a_version_and_saves_your_edits_first(client, calls):  # noqa: F811
    persona(client, "By hand.")
    pid = change(*GREET, *LINE)
    p = look(client, pid)
    assert [r["name"] for r in p["edits"]["agent"]] == ["greeting"]
    assert [r["change"] for r in p["edits"]["guidelines"]] == ["added"]
    assert (p["version"], p["undo"], p["restores"], p["broken_callers"]) == (None, None, None, [])
    status, out = apply(client, pid, **SEEN)
    assert status == 200 and (out["saved_before"], out["version_skipped"]) == (2, None)
    version = out["version"]
    assert (version["number"], version["message"], version["author"]) == (3, "Greet shorter", "copilot")
    assert [c["proposal_id"] for c in version["changes"]] == [pid]
    assert listed(client) == [
        (3, "Greet shorter", "copilot"),
        (2, "Changed the persona", "you"),
        (1, "First version", "you"),
    ]
    done = out["proposal"]
    assert (done["version"], done["undo"], done["edits"]) == (3, {"to": 2}, p["edits"])
    with session_scope() as s:
        assert store.config_at(s, CLINIC, 3) == draft(client)["config"]


def test_undo_goes_back_and_keeps_what_came_after(client, calls):  # noqa: F811
    persona(client, "By hand.")
    before = draft(client)["config"]
    pid = change(*GREET)
    apply(client, pid, **SEEN)
    persona(client, "After it.")
    out = client.post(f"/api/proposals/{pid}/undo").json()
    assert out["draft"]["config"] == before and out["saved_before"] == 4 and out["applied"] == []
    assert (out["version"]["number"], out["version"]["message"], out["version"]["author"]) == (5, "Back to v2", "you")
    assert (out["proposal"]["undo"], out["proposal"]["version"], out["proposal"]["in_draft"]) == (None, 3, False)
    assert refused(client, pid, "undo")["code"] == "not_ready"


def test_undo_is_there_until_the_next_version_and_open_pages_hear_it(client, calls):  # noqa: F811
    first, second = change(*GREET), change(*LINE, title="Add a line")
    assert refused(client, first, "undo")["code"] == "not_ready"  # not applied yet
    apply(client, first, **SEEN)
    persona(client, "By hand.")
    assert look(client, first)["undo"] == {"to": 1}  # an edit alone takes nothing away

    def heard(pid):
        events = [e["proposal"] for e in stream._channels[CLINIC].recent if e["type"] == "proposal.updated"]
        return [p["undo"] for p in events if p["id"] == pid]

    client.post(f"{AGENT}/versions")
    assert look(client, first)["undo"] is None and heard(first)[-1] is None
    apply(client, second, **SEEN)
    assert look(client, second)["undo"] == {"to": 3}


def test_a_draft_with_errors_can_be_applied_to_and_undone(client, calls):  # noqa: F811
    edit(client, break_it)
    broken = draft(client)["config"]
    status, out = apply(client, change(*GREET), **SEEN)
    assert status == 200 and out["version"] is None and out["saved_before"] is None
    assert out["version_skipped"].startswith("No version was made, because the draft has an error. ")
    assert out["proposal"]["undo"] is None and len(listed(client)) == 1
    # A change that repairs it is a version. What it was before is none, and that is said.
    edge = step(broken, "greeting")["edges"][0]["id"]
    fix = change({"op": "retarget_transition", "transition": edge, "target": "ask_intent"})
    status, out = apply(client, fix, **SEEN)
    assert out["version"]["number"] == 2 and "had errors" in out["version_skipped"]
    assert out["proposal"]["undo"] == {"to": None}
    out = client.post(f"/api/proposals/{fix}/undo").json()
    assert step(out["draft"]["config"], "greeting")["edges"][0]["target"] == "nowhere"
    assert out["version"] is None and "has an error" in out["version_skipped"]


def test_a_change_made_again_counts_once(client, calls):  # noqa: F811
    edit(client, break_it)  # so nothing here makes a version
    before = draft(client)["config"]
    apply(client, change(*GREET, title="First"), **SEEN)
    edit(client, lambda c: c.update(before))
    apply(client, change(*GREET, title="Again"), **SEEN)
    with session_scope() as s:
        assert [r["title"] for r in proposals.changes_since(s, CLINIC)] == ["Again"]


def test_an_empty_agent_is_no_version(client):
    agent = client.post("/api/agents", json={}).json()["agent"]["id"]
    ops = [
        {"op": "add_step", "name": "hello", "instructions": "Hi.", "end": True},
        {"op": "set_start", "step": "hello"},
    ]
    with session_scope() as s:
        pid = proposals.create(s, agent, kind="change", ops=ops, title="Say hello").id
        proposals.finish(s, pid)
    out = client.post(f"/api/proposals/{pid}/apply", json=SEEN).json()
    assert (out["version"]["number"], out["saved_before"], out["version_skipped"]) == (1, None, None)
    out = client.post(f"/api/proposals/{pid}/undo").json()
    assert out["draft"]["config"]["nodes"] == [] and out["version"] is None and out["version_skipped"]


def test_nothing_is_written_when_the_draft_moved_on(client, calls, monkeypatch):  # noqa: F811
    """Somebody saves the draft just before the change is written: the whole Apply is off, versions included."""
    persona(client, "By hand.")
    pid, real = change(*GREET), store.hold_draft

    def late(session, row):
        with session_scope() as s:
            store.save_draft(s, CLINIC, {**store.config_at(s, CLINIC, "draft"), "persona": "Theirs."})
        real(session, row)

    monkeypatch.setattr(store, "hold_draft", late)
    assert refused(client, pid, **SEEN)["code"] == "stale_draft"
    r = client.post(f"{AGENT}/versions/1/restore")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_draft"
    assert draft(client)["config"]["persona"] == "Theirs." and len(listed(client)) == 1
    assert look(client, pid)["state"] == "ready"


# ---- going back ----------------------------------------------------------------------------


def test_restore_is_a_new_version_and_loses_nothing(client, calls):  # noqa: F811
    first = draft(client)["config"]
    persona(client, "Two.")
    client.post(f"{AGENT}/versions")
    persona(client, "Unsaved.")
    out = client.post(f"{AGENT}/versions/1/restore").json()
    assert (out["draft"]["config"], out["saved_before"], out["version"]["number"]) == (first, 3, 4)
    assert out["version"]["message"] == "Back to v1"
    again = client.post(f"{AGENT}/versions/1/restore").json()
    assert (again["version"], again["saved_before"], again["version_skipped"]) == (None, None, None)
    assert again["draft"]["revision"] == out["draft"]["revision"] and len(listed(client)) == 4
    # The draft is an old version already, by hand: that needs no version of its own on the way.
    edit(client, lambda c: c.update(persona="Two."))
    out = client.post(f"{AGENT}/versions/2/restore").json()
    assert (out["saved_before"], out["version"]["number"], out["version"]["message"]) == (None, 5, "Back to v2")


def test_a_restore_card_goes_back_on_todays_draft(client, calls):  # noqa: F811
    first = draft(client)["config"]
    persona(client, "Two.")
    client.post(f"{AGENT}/versions")
    pid = restore(1)
    p = look(client, pid)
    assert (p["kind"], p["restores"], p["op_lines"]) == ("restore", 1, ["Go back to version 1"])
    assert [r["label"] for r in p["edits"]["agent"]] == ["Persona"]
    # Edits made after the card appeared: it shows that they go, and applying it saves them.
    edit(client, lambda c: (c.update(persona="Three."), step(c, "greeting").update(role_message="Kind.")))
    p = look(client, pid)
    assert p["clashes"] == [] and p["config"] == first
    assert [r.get("label") or r["name"] for r in p["edits"]["agent"]] == ["greeting", "Persona"]
    assert p["estimate"] is not None  # the callers can notice it
    out = apply(client, pid, **SEEN)[1]
    assert (out["saved_before"], out["version"]["number"], out["version"]["message"]) == (3, 4, "Back to v1")
    assert out["draft"]["config"] == first and out["proposal"]["undo"] == {"to": 3}
    with session_scope() as s:
        assert store.config_at(s, CLINIC, 3)["persona"] == "Three."
    with pytest.raises(OpError, match="already is version 1"):
        restore(1)


# ---- what is checked goes by what changes --------------------------------------------------


def test_a_change_of_the_voice_alone_calls_nobody(client):
    """Test calls are text: they can't hear it."""
    other = next(v for v in VOICES if v != DEFAULT_VOICE_ID)
    edit(client, lambda c: c.update(voice_id=other))
    assert client.post(f"{AGENT}/versions", json={}).status_code < 300
    p = look(client, restore(1))
    assert [r["label"] for r in p["edits"]["agent"]] == ["Voice"] and p["estimate"] is None


def test_a_change_to_guidelines_alone_calls_nobody(client, calls):  # noqa: F811
    pid = change(*LINE)
    assert look(client, pid)["estimate"] is None and refused(client, pid, "test")["code"] == "nothing_to_run"
    assert apply(client, pid)[0] == 200
    assert look(client, change(*GREET, seed_ids=["sd_book"]))["estimate"]["targets"] == 1


@pytest.mark.parametrize("kind", ["change", "graph"])
def test_a_check_that_points_at_nothing_fails(client, calls, kind):  # noqa: F811
    config = draft(client)["config"]
    rule = next(r for g in config["guidelines"] for r in g["checks"] if r["id"] == "rule_verify")
    gone = {"op": "remove_step", "step": "ask_intent", "callers_go_to": "transfer"}
    p = look(client, make(kind, [gone]))
    assert p["gate"]["graph"] == "failed"
    assert [r["text"] for r in p["gate"]["reasons"] if rule["text"] in r["text"]] == [
        f"'{rule['text']}' can't be checked any more. It names the step ask_intent, which is gone."
    ]
    # Taking the check out in the same change is fine.
    p = look(client, change(gone, {"op": "remove_rule", "rule": "rule_verify"}))
    assert not [r for r in p["gate"]["reasons"] if rule["text"] in r["text"]]


def test_callers_who_should_end_in_a_removed_step_are_named(client, calls):  # noqa: F811
    p = look(client, change({"op": "remove_step", "step": "confirm", "callers_go_to": "transfer"}))
    assert {"id": "sd_book", "name": "Books a new appointment"} in p["broken_callers"]


# ---- the list ------------------------------------------------------------------------------


def test_the_list_has_messages_and_edits(client):
    persona(client, "Two.")
    body = {"message": " Kinder. "}
    assert client.post(f"{AGENT}/versions", json=body).json()["version"]["message"] == "Kinder."
    two, one = client.get(f"{AGENT}/versions").json()
    assert one["edits"] is None and [r["label"] for r in two["edits"]["agent"]] == ["Persona"] and "note" not in one
    said = client.patch(f"{AGENT}/versions/2", json={"message": "Much kinder"}).json()
    assert (said["message"], said["author"]) == ("Much kinder", "you")
    assert client.patch(f"{AGENT}/versions/2", json={"message": " "}).status_code == 422
    assert client.patch(f"{AGENT}/versions/9", json={"message": "x"}).status_code == 404


def test_the_drafts_edits(client):
    get = lambda: client.get(f"{AGENT}/draft/edits").json()  # noqa: E731
    nothing = {"agent": [], "guidelines": []}
    assert get() == {"base": 1, "edits": nothing, "count": 0, "message": None, "errors": 0}
    edit(client, lambda c: step(c, "greeting")["meta"].update(x=1))
    assert (get()["count"], get()["message"]) == (0, "Changed the layout")
    edit(client, break_it)
    now = get()
    assert (now["count"], now["errors"]) == (1, 1) and now["message"].startswith("Changed where ")
    agent = client.post("/api/agents", json={}).json()["agent"]["id"]
    new = client.get(f"/api/agents/{agent}/draft/edits").json()
    assert (new["base"], new["edits"], new["count"]) == (None, None, 0) and new["errors"]


def test_reworded_a_copilots_version_stays_the_copilots(client, calls):  # noqa: F811
    apply(client, change(*GREET), **SEEN)
    out = client.patch(f"{AGENT}/versions/2", json={"message": "Mine"}).json()
    assert (out["message"], out["author"]) == ("Mine", "copilot")


# ---- starting over and older databases -----------------------------------------------------


def test_an_old_change_does_not_take_a_new_version_for_its_own(client, calls):  # noqa: F811
    from app import demo

    pid = change(*GREET)
    apply(client, pid, **SEEN)
    with session_scope() as s:
        demo.start_over(s)
        assert s.get(ProposalVersion, pid) is None
    persona(client, "New.")
    assert client.post(f"{AGENT}/versions").json()["version"]["number"] == 2
    p = look(client, pid)
    assert (p["state"], p["version"], p["undo"]) == ("applied", None, None)
    assert p["edits"]["agent"]  # still what it did then


def test_deleting_the_agent_leaves_no_rows(client, calls):  # noqa: F811
    apply(client, change(*GREET), **SEEN)
    assert client.delete(AGENT).status_code == 204
    with session_scope() as s:
        for table in (AgentVersion, ProposalVersion, VersionNote, VersionAuthor):
            assert [r for r in s.query(table).all() if getattr(r, "agent_id", CLINIC) == CLINIC] == []


def test_a_database_from_before_reads_as_it_is(client, calls):  # noqa: F811
    """Applied and saved by an older app: no messages, no links."""
    pid = make(ops=MOVE_FIX)
    apply(client, pid, **SEEN)
    with session_scope() as s:
        for table in (ProposalVersion, VersionNote, VersionAuthor):
            table.__table__.drop(s.connection())
    from app.db import init_db

    init_db()
    gate._told.clear()
    p = look(client, pid)
    assert (p["state"], p["version"], p["undo"], p["in_draft"]) == ("applied", None, None, True)
    (number, message, author), _ = listed(client)
    assert (number, author) == (2, "you") and "added the step Find new day and" in message
    assert json.dumps(p["edits"]["agent"])
