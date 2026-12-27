"""Calls on the draft as it is: no version is made, and the call shows in the lists with the agent it ran on."""

import pytest

from app import store, text_session
from app.db import session_scope
from app.launch import LaunchError, prepare_call
from harness import batch
from tests.helpers import fake_llm, fake_seed_calls

REMINDER = "appointment_reminder"
AGENT = f"/api/agents/{REMINDER}"
START = {"record_id": "appointment-appt-5001", "draft": True}


def edit(client, **fields) -> dict:
    config = client.get(AGENT).json()["draft"]["config"] | fields
    assert client.put(f"{AGENT}/draft", json={"config": config}).status_code == 200
    return config


def test_a_text_call_on_the_draft(client, monkeypatch):
    monkeypatch.setattr(text_session, "create_llm", fake_llm([]))
    config = edit(client, persona="Not saved.")
    call_id = client.post(f"{AGENT}/text-calls", json=START).json()["call_id"]
    client.post(f"/api/text-calls/{call_id}/end")
    assert len(client.get(f"{AGENT}/versions").json()) == 1
    (row,) = client.get(f"{AGENT}/calls").json()
    assert (row["id"], row["version_number"], row["source"], row["on_draft"]) == (call_id, None, "test", True)
    edit(client, persona="Changed since.")
    assert client.get(f"/api/calls/{call_id}").json()["config"] == config  # what it ran on, not what is there now
    # Without the flag it is the latest version, as before.
    call_id = client.post(f"{AGENT}/text-calls", json={**START, "draft": False}).json()["call_id"]
    client.post(f"/api/text-calls/{call_id}/end")
    call = client.get(f"/api/calls/{call_id}").json()
    assert (call["call"]["version_number"], call["call"]["on_draft"], call["config"]) == (1, False, None)


def test_a_voice_call_takes_the_same_body(client):
    edit(client, persona="Not saved.")
    prepared = prepare_call({"agent_id": REMINDER, "version": 1, **START}, meta={"mode": "voice"})
    assert prepared.config.persona == "Not saved."
    assert prepared.recorder.version_number is None and prepared.recorder.meta["on_draft"] is True


def test_what_a_draft_call_refuses(client):
    config = client.get(AGENT).json()["draft"]["config"]
    edit(client, nodes=[{**config["nodes"][0], "edges": [{**config["nodes"][0]["edges"][0], "target": "nowhere"}]}])
    refused = client.post(f"{AGENT}/text-calls", json=START)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "invalid_agent"
    for body, code in (
        ({"agent_id": REMINDER, "draft": "yes"}, "bad_request"),
        ({"agent_id": "x", "draft": True}, "unknown_agent"),
    ):
        with pytest.raises(LaunchError) as e:
            prepare_call(body)
        assert e.value.code == code


def test_calls_of_a_proposal_stay_hidden(client):
    with session_scope() as s:
        store.create_call(s, agent_id=REMINDER, version_number=None, source="simulated", meta={"proposal_id": "p"})
    assert client.get(f"{AGENT}/calls").json() == []
    (row,) = client.get(f"{AGENT}/calls?unsaved=1").json()
    assert row["on_draft"] is False


def test_test_callers_show_in_the_list_when_asked_to(client, monkeypatch):
    from app import tasks

    fake = fake_seed_calls(monkeypatch, "clinic_scheduler")
    agent = "/api/agents/clinic_scheduler"

    def ran(**body) -> list[dict]:
        assert client.post(f"{agent}/seed-runs", json={"seed_ids": ["sd_book"], **body}).status_code == 202
        while tasks.running("callers"):
            client.get("/api/health")
        return client.get(f"{agent}/calls").json()

    assert ran() == [] and [c["on_draft"] for c in ran(draft=True)] == [True] and len(fake.made) == 2


async def test_a_scenario_runs_on_the_draft(client, tmp_path, monkeypatch):
    edit(client, persona="Not saved.")
    seen = []

    async def runner(scenario, opts, directory, *, file_name):
        seen.append((opts.config.persona, opts.version, opts.meta["on_draft"], file_name))
        return {"passed": True}

    monkeypatch.setattr(batch, "run_dir", lambda _id: tmp_path)
    batch_id = batch.plan_batch(["reminder_confirm"], draft=True)
    await batch.run_batch(batch_id, runner=runner)
    assert seen == [("Not saved.", None, True, "reminder_confirm.draft")]
    with session_scope() as s:
        (item,) = store.get_batch(s, batch_id).items
    assert (item["version"], item["status"]) == (None, "done")


async def test_a_simulated_caller_on_the_draft_is_a_test_call(client, monkeypatch):
    from agent_builder.schema import AgentConfig
    from harness import runner
    from harness.scenarios import Scenario

    class Stop(Exception):
        pass

    made = {}

    class Session:
        def __init__(self, body, **kw):
            made.update(kw)
            raise Stop

    monkeypatch.setattr(runner, "TextCallSession", Session)
    config = AgentConfig.from_dict(client.get(AGENT).json()["draft"]["config"])
    scenario = Scenario(id="s", agent=REMINDER, brief="Hi.")
    for meta, source in (({"on_draft": True}, "test"), ({}, "simulated")):
        with pytest.raises(Stop):
            await runner.run_call(scenario, runner.RunOptions(config=config, meta=meta))
        assert made["source"] == source
