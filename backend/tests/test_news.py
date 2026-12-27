"""The start page: one line of news per agent, and the outline of its graph."""

import pytest

from app import store
from app.db import session_scope
from app.models import ChatRun, Proposal
from copilot import chats, proposals
from tests.test_detectors import CLINIC, detect, full  # noqa: F401
from tests.test_finding_life import finding  # noqa: F401

pytestmark = pytest.mark.usefixtures("full")


def row(client, agent=CLINIC) -> dict:
    return next(a for a in client.get("/api/agents").json() if a["id"] == agent)


def test_calls_nobody_checked_are_not_called_fine(full):  # noqa: F811
    news = row(full)["news"]
    assert news["kind"] == "unchecked" and news["calls"] > 0
    detect(full)
    assert row(full)["news"]["kind"] == "finding"


def test_a_finding_is_news_until_somebody_closes_it(full, finding):  # noqa: F811
    news = row(full)["news"]
    page = full.get(f"/api/agents/{CLINIC}/findings").json()
    waiting = [f for f in page["findings"] if f["group"] == "suggested"]
    assert news["kind"] == "finding" and news["id"] == waiting[0]["id"] and news["title"] == waiting[0]["title"]
    assert news["more"] == len(waiting) - 1 and 0 < news["calls"] <= news["of"]
    for f in waiting:
        full.patch(f"/api/findings/{f['id']}", json={"status": "dismissed"})
    assert row(full)["news"] is None


def test_a_change_for_a_finding_shows_as_that_finding(full, finding):  # noqa: F811
    finding.propose()
    news = row(full)["news"]
    assert (news["kind"], news["id"], news["group"]) == ("finding", finding.id, "ready_to_review")
    assert news["chat_id"] == finding.now()["chat_id"]


def test_the_copilot_at_work_comes_before_everything(full, finding):  # noqa: F811
    chat = chats.create(CLINIC, title="Bookings")["id"]
    with session_scope() as s:
        s.add(ChatRun(chat_id=chat))
    assert row(full)["news"] == {"kind": "working", "chat_id": chat, "on": "copilot"}


def test_a_first_draft_gives_the_agent_its_name_and_its_outline(full):  # noqa: F811
    made = full.post("/api/agents", json={"mode": "blank"}).json()["agent"]["id"]
    empty = row(full, made)
    assert empty["news"] is None and empty["drafted_name"] is None and empty["outline"] == {"steps": 0, "arrows": []}
    chat = chats.create(made, title="Build it")["id"]
    ops = [
        {"op": "set_name", "text": "Cedar Grove"},
        {"op": "add_step", "name": "hello", "instructions": "Greet."},
        {"op": "add_step", "name": "bye", "instructions": "Bye.", "end": True},
        {"op": "add_transition", "step": "hello", "name": "done", "guard": "Done.", "target": "bye"},
    ]
    with session_scope() as s:
        change = proposals.create(s, made, kind="build", ops=ops, title="First draft", chat_id=chat)
    asks = row(full, made)
    assert asks["news"] == {"kind": "unfinished", "chat_id": chat, "title": "First draft", "first": True}
    assert asks["first_draft"] and asks["drafted_name"] == "Cedar Grove"
    with session_scope() as s:
        s.get(Proposal, change.id).state = "ready"
    drafted = row(full, made)
    assert drafted["news"] == {"kind": "change", "chat_id": chat, "title": "First draft", "first": True}
    assert drafted["name"] == "Untitled agent" and drafted["drafted_name"] == "Cedar Grove"
    assert drafted["outline"] == {"steps": 2, "arrows": [[0, 1]]}


def test_the_outline_starts_at_the_start(full):  # noqa: F811
    config = full.get(f"/api/agents/{CLINIC}").json()["draft"]["config"]
    outline = row(full)["outline"]
    first = next(n for n in config["nodes"] if n["name"] == config["initial_node"])
    assert outline["steps"] == len(config["nodes"])
    assert len([a for a in outline["arrows"] if a[0] == 0]) == len({e["target"] for e in first["edges"]})
    assert detect(full)  # the page itself still works


def test_an_agent_deleted_while_the_list_is_read_is_left_out(full, monkeypatch):  # noqa: F811
    real = store.list_agents

    def then_gone(session):
        rows = real(session)
        with session_scope() as s:
            store.delete_agent(s, "claim_status_caller")
        return rows

    monkeypatch.setattr(store, "list_agents", then_gone)
    r = full.get("/api/agents")
    assert r.status_code == 200 and "claim_status_caller" not in [a["id"] for a in r.json()] and len(r.json()) == 2
