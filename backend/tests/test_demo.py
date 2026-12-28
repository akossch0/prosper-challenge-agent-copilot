"""The demo menu: the demo's agent put back to how it starts, and the build that is finished already."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app import demo, store, tasks
from app.db import session_scope
from app.models import Call, Chat, Finding, Proposal
from app.seed import reset_and_seed
from app.server import create_app
from copilot import chats, proposals, stream

AGENT = demo.AGENT_ID


@pytest.fixture
def client(tmp_db, monkeypatch):
    """The app on the set the demo runs on."""
    monkeypatch.setenv("PROSPER_CALLS", "demo")
    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.setattr(stream, "_channels", {})
    monkeypatch.setattr(chats, "_live", {})
    reset_and_seed()
    with TestClient(create_app()) as c:
        yield c


def shape(client) -> dict:
    detail = client.get(f"/api/agents/{AGENT}").json()
    return {
        "draft": detail["draft"]["config"],
        "versions": [(v["number"], v["message"]) for v in client.get(f"/api/agents/{AGENT}/versions").json()],
        "calls": sorted(c["id"] for c in client.get(f"/api/agents/{AGENT}/calls").json()),
        "callers": sorted(x["id"] for x in client.get(f"/api/agents/{AGENT}/seeds").json()),
        "findings": client.get(f"/api/agents/{AGENT}/findings").json()["findings"],
    }


def test_starting_over_puts_the_agent_back_and_keeps_its_chats(client):
    before = shape(client)
    found = client.post(f"/api/agents/{AGENT}/findings/run").json()["findings"]
    assert found
    with session_scope() as s:
        s.add(chat := Chat(agent_id=AGENT, title="What went wrong?", model="gpt-6.2-sol"))
        s.flush()
        chat_id = chat.id
        s.get(Finding, found[0]["id"]).chat_id = chat_id
        config = {**store.get_draft(s, AGENT).config, "name": "Renamed"}
        store.save_draft(s, AGENT, config)
        store.create_version(s, AGENT)
        s.add(Call(agent_id=AGENT, version_number=4, source="test"))
        open_ = Proposal(agent_id=AGENT, chat_id=chat_id, kind="graph", title="Fix", state="ready", base_revision=1)
        s.add(open_)
        s.flush()
        pid, revision = open_.id, store.get_draft(s, AGENT).revision

    assert client.post("/api/demo/start-over").json() == {"agent_id": AGENT}
    assert shape(client) == before
    assert client.get(f"/api/agents/{AGENT}").json()["draft"]["revision"] > revision
    assert [c["id"] for c in client.get(f"/api/agents/{AGENT}/chats").json()] == [chat_id]
    with session_scope() as s:
        assert s.get(Proposal, pid).state == "discarded"
        assert s.exec(select(Finding).where(Finding.agent_id == AGENT)).all() == []
        assert proposals.changes_since(s, AGENT) == []
    # And once more, from clean, and after the agent was deleted.
    assert client.post("/api/demo/start-over").status_code == 200 and shape(client) == before
    client.delete(f"/api/agents/{AGENT}")
    assert client.post("/api/demo/start-over").status_code == 200 and shape(client) == before


def test_starting_over_waits_for_a_live_call(client):
    before = shape(client)
    with tasks.holding(AGENT, "text", recorder=None):
        refused = client.post("/api/demo/start-over")
    assert refused.status_code == 409 and "End it first" in refused.json()["detail"]
    assert shape(client) == before


def test_the_finished_build_opens_ready_and_a_used_one_is_left_alone(client):
    first = client.post("/api/demo/finished-build").json()
    agent_id = first["agent_id"]
    assert client.post("/api/demo/finished-build").json() == first  # untouched: the same one
    chat = client.get(f"/api/chats/{first['chat_id']}").json()
    assert chat["chat"]["run"]["status"] == "done" and len(chat["items"]) > 10
    (proposal,) = client.get(f"/api/agents/{agent_id}/proposals").json()
    assert (proposal["state"], proposal["kind"], proposal["clashes"]) == ("ready", "change", [])
    assert proposal["gate"]["graph"] == "passed"
    assert proposal["id"].startswith("p_")  # the chat hides the ids of changes by what they start with
    callers = {x["id"] for x in client.get(f"/api/agents/{agent_id}/seeds").json()} | set(proposal["seed_ids"])
    assert callers and all(i.startswith("sd_") for i in callers)

    draft = client.get(f"/api/agents/{agent_id}").json()["draft"]
    applied = client.post(
        f"/api/proposals/{proposal['id']}/apply", json={"base_revision": draft["revision"], "accept": ["calls_not_run"]}
    )
    assert applied.status_code == 200, applied.text
    second = client.post("/api/demo/finished-build").json()
    assert second["agent_id"] != agent_id and second["chat_id"] != first["chat_id"]
    assert client.get(f"/api/chats/{first['chat_id']}").status_code == 200
    (fresh,) = client.get(f"/api/agents/{second['agent_id']}/proposals").json()
    assert fresh["state"] == "ready"
    # Starting over is about the other agent.
    client.post("/api/demo/start-over")
    assert client.get(f"/api/chats/{second['chat_id']}").status_code == 200


def test_the_finished_fix_opens_on_the_agent_as_it_starts(client):
    before = shape(client)
    assert client.get("/api/demo/in-use").json() == {"in_use": False}
    first = client.post("/api/demo/finished-fix").json()
    assert client.get("/api/demo/in-use").json() == {"in_use": False}  # what came with it is nobody's work
    assert client.post("/api/demo/finished-fix").json() == first
    (proposal,) = client.get(f"/api/agents/{AGENT}/proposals").json()
    assert (proposal["state"], proposal["kind"], proposal["clashes"]) == ("ready", "change", [])
    assert (proposal["gate"]["graph"], proposal["gate"]["calls"]) == ("passed", "passed")
    assert proposal["gate"]["calls_on_older_draft"] is False
    called = {
        i for x in proposal["gate"]["seeds"] for k in ("before", "after") for i in (x[k] or {}).get("call_ids", [])
    }
    assert len(called) == 19 and all(client.get(f"/api/calls/{i}").status_code == 200 for i in called)
    assert client.get(f"/api/agents/{AGENT}").json()["draft"]["config"] == before["draft"]

    accept = {"accept": ["graph_failed"]}
    assert client.post(f"/api/proposals/{proposal['id']}/apply", json=accept).status_code == 200
    assert client.get("/api/demo/in-use").json() == {"in_use": True}
    second = client.post("/api/demo/finished-fix").json()
    assert second["chat_id"] != first["chat_id"]
    assert [c["id"] for c in client.get(f"/api/agents/{AGENT}/chats").json()] == [second["chat_id"]]
    assert client.get("/api/demo/in-use").json() == {"in_use": False}
    client.post("/api/demo/start-over")
    assert shape(client) == before


def test_an_edit_or_a_call_counts_as_in_use(client):
    with session_scope() as s:
        store.save_draft(s, AGENT, {**store.get_draft(s, AGENT).config, "name": "Renamed"})
    assert client.get("/api/demo/in-use").json() == {"in_use": True}
    client.post("/api/demo/start-over")
    with session_scope() as s:
        s.add(Call(agent_id=AGENT, version_number=3, source="test"))
    assert client.get("/api/demo/in-use").json() == {"in_use": True}
