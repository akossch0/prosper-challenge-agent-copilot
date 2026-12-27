"""API, store, recorder and launch tests against a temp SQLite file (PROSPER_DB)."""

import pytest

from app.launch import LaunchError, prepare_call, resolve_launch
from app.recorder import CallRecorder
from tests.helpers import FakeFlowManager, minimal

BASELINE_IDS = {"clinic_scheduler", "claim_status_caller", "appointment_reminder"}


def new_agent(client, **body):
    r = client.post("/api/agents", json={"mode": "blank", **body})
    assert r.status_code == 201, r.text
    return r.json()["agent"]["id"]


async def record_call(agent_id, version=1, *, reach_end=True, emitted=None):
    """Simulate a call through the recorder the way the compiled flow drives it."""

    async def emit(msg):
        if emitted is not None:
            emitted.append(msg)

    rec = CallRecorder(
        agent_id=agent_id,
        version_number=version,
        source="simulated",
        inputs={"x": "1"},
        model="gpt-6-luna",
        end_steps={"b"},
        emitter=emit,
        scenario_id="tester",
    )
    await rec.start()
    await rec.on_step("a")
    await rec.turn("agent", "Hi there")
    await rec.turn("caller", "Hello")
    await rec.turn("caller", "   ")  # ignored
    await rec.on_tool_call(step="a", tool="lookup_patient", args={"full_name": "Dana"})
    await rec.on_tool_result(step="a", tool="lookup_patient", result={"found": True})
    if reach_end:
        await rec.on_transition(from_step="a", to_step="b", function="go_b", fields={"x": "y"}, is_global=False)
        await rec.on_step("b")
    await rec.end(flow_state={"x": "y"})
    await rec.end()  # idempotent
    return rec


# ---- meta -----------------------------------------------------------------------------


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["db"] == "ok" and body["version"]


def test_schema_tools_records(client):
    schema = client.get("/api/schema/agent").json()
    assert schema["title"] == "AgentConfig" and "nodes" in schema["properties"]
    tools = client.get("/api/tools").json()
    assert {t["name"] for t in tools} >= {"lookup_patient", "book_appointment", "lookup_claim"}
    records = client.get("/api/records").json()
    assert {r["kind"] for r in records} == {"patient", "claim", "appointment"}
    assert all({"id", "label", "fields"} <= set(r) for r in records)


def test_validate(client):
    assert client.post("/api/validate", json={"config": minimal()}).json() == {"problems": []}
    bad = minimal()
    bad["nodes"][0]["edges"][0]["target"] = "nowhere"
    codes = [p["code"] for p in client.post("/api/validate", json={"config": bad}).json()["problems"]]
    assert "unknown_target" in codes
    r = client.post("/api/validate", json={"config": {"name": "x", "nodes": "not a list"}})
    assert r.status_code == 422


# ---- agents ---------------------------------------------------------------------------


NEWS = ("news", "outline", "drafted_name", "first_draft")  # tests/test_news.py


def test_seeded_baselines(client):
    rows = client.get("/api/agents").json()
    assert {r["id"] for r in rows} == BASELINE_IDS
    for r in rows:
        assert r["latest_version"] == 1
        assert r["problem_count"] == 0
        assert set(r) == {"id", "name", "latest_version", "updated_at", "problem_count", *NEWS}
    detail = client.get("/api/agents/clinic_scheduler").json()
    assert detail["draft_matches_latest"] is True
    assert detail["latest_version"]["number"] == 1


def test_create_blank_duplicate_import(client):
    blank_id = new_agent(client, name="Fresh")
    d = client.get(f"/api/agents/{blank_id}").json()
    assert d["agent"]["name"] == "Fresh" and d["draft"]["config"]["name"] == "Fresh"
    assert d["latest_version"] is None
    assert {p["code"] for p in d["problems"]} >= {"no_steps"}

    r = client.post("/api/agents", json={"mode": "duplicate", "from_agent_id": "clinic_scheduler"})
    assert r.status_code == 201
    dup = r.json()
    assert dup["agent"]["name"] == "Clinic Scheduler (copy)"
    assert len(dup["draft"]["config"]["nodes"]) > 0 and dup["latest_version"] is None

    r = client.post("/api/agents", json={"mode": "import", "config": minimal(name="Imported")})
    assert r.status_code == 201 and r.json()["agent"]["name"] == "Imported"
    assert r.json()["problems"] == []

    assert client.post("/api/agents", json={"mode": "import"}).status_code == 422
    assert client.post("/api/agents", json={"mode": "import", "config": {"nodes": []}}).status_code == 422
    assert client.post("/api/agents", json={"mode": "duplicate", "from_agent_id": "nope"}).status_code == 404
    assert len(client.get("/api/agents").json()) == 6


def test_rename_and_delete(client):
    agent_id = new_agent(client, name="Old")
    r = client.patch(f"/api/agents/{agent_id}", json={"name": "New"})
    assert r.status_code == 200
    assert r.json()["agent"]["name"] == "New" and r.json()["draft"]["config"]["name"] == "New"
    assert client.patch(f"/api/agents/{agent_id}", json={"name": "  "}).status_code == 422
    assert client.patch("/api/agents/nope", json={"name": "x"}).status_code == 404

    client.put(f"/api/agents/{agent_id}/draft", json={"config": minimal(name="New")})
    client.post(f"/api/agents/{agent_id}/versions")
    assert client.delete(f"/api/agents/{agent_id}").status_code == 204
    assert client.get(f"/api/agents/{agent_id}").status_code == 404
    assert client.delete(f"/api/agents/{agent_id}").status_code == 404


def test_draft_save_with_problems(client):
    agent_id = new_agent(client)
    broken = minimal(name="Broken")
    broken["nodes"][0]["edges"][0]["target"] = "ghost"
    r = client.put(f"/api/agents/{agent_id}/draft", json={"config": broken})
    assert r.status_code == 200
    body = r.json()
    assert body["draft"]["config"]["nodes"][0]["edges"][0]["target"] == "ghost"
    assert "unknown_target" in [p["code"] for p in body["problems"]]
    # Name follows the config; the list counts problems.
    row = next(a for a in client.get("/api/agents").json() if a["id"] == agent_id)
    assert row["name"] == "Broken" and row["problem_count"] >= 1
    # Shape error: 422, draft unchanged.
    r = client.put(f"/api/agents/{agent_id}/draft", json={"config": {"name": "x", "nodes": [{"edges": []}]}})
    assert r.status_code == 422
    assert client.get(f"/api/agents/{agent_id}").json()["draft"]["config"]["name"] == "Broken"
    assert client.put("/api/agents/nope/draft", json={"config": minimal()}).status_code == 404


# ---- versions -------------------------------------------------------------------------


def test_versions_numbering_dedupe_restore(client):
    agent_id = new_agent(client, name="V")
    client.put(f"/api/agents/{agent_id}/draft", json={"config": minimal(name="V")})

    r = client.post(f"/api/agents/{agent_id}/versions")
    assert r.status_code == 201
    assert r.json()["created"] is True and r.json()["version"]["number"] == 1

    # Unchanged draft: the latest version comes back, no new number.
    r = client.post(f"/api/agents/{agent_id}/versions")
    assert r.status_code == 200
    assert r.json()["created"] is False and r.json()["version"]["number"] == 1

    changed = minimal(name="V", persona="Different persona.")
    client.put(f"/api/agents/{agent_id}/draft", json={"config": changed})
    assert client.get(f"/api/agents/{agent_id}").json()["draft_matches_latest"] is False
    r = client.post(f"/api/agents/{agent_id}/versions")
    assert r.status_code == 201 and r.json()["version"]["number"] == 2

    # A draft with errors still saves, but does not become a version.
    broken = minimal(name="V", initial_node="missing")
    assert client.put(f"/api/agents/{agent_id}/draft", json={"config": broken}).status_code == 200
    r = client.post(f"/api/agents/{agent_id}/versions")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_agent"
    assert any(p["code"] == "missing_start" for p in r.json()["detail"]["problems"])
    assert client.get(f"/api/agents/{agent_id}/json").json()["initial_node"] == "missing"
    assert client.get(f"/api/agents/{agent_id}/json?ref=2").json()["persona"] == "Different persona."

    versions = client.get(f"/api/agents/{agent_id}/versions").json()
    assert [v["number"] for v in versions] == [2, 1]

    v2 = client.get(f"/api/agents/{agent_id}/versions/2").json()
    assert v2["config"]["persona"] == "Different persona." and v2["problems"] == []
    assert client.get(f"/api/agents/{agent_id}/versions/9").status_code == 404

    r = client.post(f"/api/agents/{agent_id}/versions/1/restore")
    assert r.status_code == 200
    assert r.json()["draft"]["config"] == client.get(f"/api/agents/{agent_id}/versions/1").json()["config"]
    assert r.json()["problems"] == []
    # Restoring v1 and snapshotting gives v4 (latest is v3, which differs).
    assert client.post(f"/api/agents/{agent_id}/versions").json()["version"]["number"] == 3
    assert client.post(f"/api/agents/{agent_id}/versions/9/restore").status_code == 404
    assert client.post("/api/agents/nope/versions").status_code == 404


# ---- calls ----------------------------------------------------------------------------


async def test_calls_list_and_detail(client):
    emitted = []
    rec = await record_call("clinic_scheduler", emitted=emitted)
    await record_call("clinic_scheduler", reach_end=False)

    calls = client.get("/api/agents/clinic_scheduler/calls").json()
    assert len(calls) == 2
    assert {c["outcome"] for c in calls} == {"completed", "hung_up"}
    assert all(c["source"] == "simulated" and c["version_number"] == 1 for c in calls)

    detail = client.get(f"/api/calls/{rec.call_id}").json()
    call = detail["call"]
    assert call["outcome"] == "completed" and call["end_step"] == "b"
    assert call["collected"] == {"x": "y"} and call["duration_s"] is not None
    assert call["meta"]["path"] == ["a", "b"]
    assert [(t["role"], t["text"], t["step"]) for t in detail["turns"]] == [
        ("agent", "Hi there", "a"),
        ("caller", "Hello", "a"),
    ]
    types = [e["type"] for e in detail["events"]]
    assert types == [
        "call_started",
        "step_entered",
        "turn",
        "turn",
        "tool_call",
        "tool_result",
        "transition",
        "step_entered",
        "call_ended",
    ]
    assert [e["seq"] for e in detail["events"]] == list(range(1, 10))

    # What the emitter got matches the rows, with the prosper. prefix.
    assert [m["type"] for m in emitted] == ["prosper." + t for t in types]
    assert all(m["call_id"] == rec.call_id for m in emitted)
    transition = emitted[6]
    assert transition["from"] == "a" and transition["to"] == "b" and transition["global"] is False
    assert emitted[-1]["outcome"] == "completed" and emitted[-1]["path"] == ["a", "b"]

    assert client.get("/api/calls/nope").status_code == 404
    assert client.get("/api/agents/nope/calls").status_code == 404

    # Deleting the agent removes its calls.
    client.delete("/api/agents/clinic_scheduler")
    assert client.get(f"/api/calls/{rec.call_id}").status_code == 404


async def test_recorder_without_persistence(client):
    emitted = []

    async def emit(m):
        emitted.append(m)

    rec = CallRecorder(agent_id=None, version_number=None, persist=False, emitter=emit, end_steps={"b"})
    await rec.start()
    await rec.on_step("b")
    await rec.end()
    assert rec.call_id is None and rec.outcome == "completed"
    assert [m["type"] for m in emitted] == ["prosper.call_started", "prosper.step_entered", "prosper.call_ended"]


async def test_recorder_survives_broken_emitter(client):
    async def broken(_m):
        raise RuntimeError("channel closed")

    rec = CallRecorder(agent_id="clinic_scheduler", version_number=1, emitter=broken)
    await rec.start()
    await rec.on_step("a")
    await rec.end("error", reason="boom")
    detail = client.get(f"/api/calls/{rec.call_id}").json()
    assert detail["call"]["outcome"] == "error" and detail["call"]["meta"]["end_reason"] == "boom"
    assert len(detail["events"]) == 3


# ---- launch (what bot.py does with the /start body) -----------------------------------


def test_resolve_launch(client):
    launch = resolve_launch({"agent_id": "claim_status_caller", "record_id": "claim-nf2026-118804"})
    assert launch.version_number == 1
    declared = {i.name for i in launch.config.inputs}
    assert set(launch.inputs) <= declared and launch.inputs["claim_number"]

    override = resolve_launch(
        {"agent_id": "claim_status_caller", "record_id": "claim-nf2026-118804", "inputs": {"claim_number": "X1"}}
    )
    assert override.inputs["claim_number"] == "X1"

    for body, code in [
        ({}, "bad_request"),
        ({"agent_id": "nope"}, "unknown_agent"),
        ({"agent_id": "clinic_scheduler", "version": 7}, "unknown_version"),
        ({"agent_id": "clinic_scheduler", "record_id": "nope"}, "unknown_record"),
    ]:
        with pytest.raises(LaunchError) as e:
            resolve_launch(body)
        assert e.value.code == code


def test_prepare_call_refusals_and_success(client):
    with pytest.raises(LaunchError) as e:
        prepare_call({"agent_id": "claim_status_caller"})
    assert e.value.code == "missing_inputs" and "claim_number" in e.value.details["missing"]

    agent_id = new_agent(client, name="Empty")
    with pytest.raises(LaunchError) as e:
        prepare_call({"agent_id": agent_id})
    assert e.value.code == "no_version"

    # An empty agent cannot become a version, so it still has none.
    assert client.post(f"/api/agents/{agent_id}/versions").status_code == 422
    with pytest.raises(LaunchError) as e:
        prepare_call({"agent_id": agent_id})
    assert e.value.code == "no_version"

    call = prepare_call({"agent_id": "appointment_reminder", "record_id": "appointment-appt-5001"})
    assert call.compiled.initial_step == "right_party_check"
    assert call.recorder.call_id is None  # no call row until start()
    assert "closing" in call.recorder.end_steps

    from agent_builder import AgentConfig

    fallback = prepare_call({}, fallback_config=AgentConfig.from_dict(minimal()))
    assert fallback.recorder.persist is False


async def test_prepared_call_records_through_compiled_flow(client):
    call = prepare_call({"agent_id": "clinic_scheduler"})
    rec = call.recorder
    await rec.start()
    fm = FakeFlowManager()
    await call.compiled.initialize(fm)
    fm.caller_says("Hi, I'd like to book.")
    node = call.compiled.initial_node
    transition = next(f for f in node["functions"] if f.name not in {"lookup_patient"})
    _, nxt = await transition.handler({}, fm)
    await fm.set_node(nxt)
    await rec.end(flow_state=fm.state)
    events = client.get(f"/api/calls/{rec.call_id}").json()["events"]
    assert [e["type"] for e in events][:4] == ["call_started", "step_entered", "transition", "step_entered"]
    assert events[2]["data"]["function"] == transition.name


# ---- dev routes -----------------------------------------------------------------------


async def test_dev_routes_404_without_dev(client):
    rec = await record_call("clinic_scheduler")
    assert client.post("/api/dev/reset").status_code == 404
    assert client.get(f"/api/dev/calls/{rec.call_id}/trace").status_code == 404


async def test_dev_routes_with_dev(client, monkeypatch):
    monkeypatch.setenv("DEV", "1")
    rec = await record_call("clinic_scheduler")

    trace = client.get(f"/api/dev/calls/{rec.call_id}/trace").json()
    assert trace["flow_state"] == {"x": "y"} and trace["path"] == ["a", "b"]
    assert len(trace["turns"]) == 2 and trace["events"][-1]["type"] == "call_ended"
    assert client.get("/api/dev/calls/nope/trace").status_code == 404

    new_agent(client, name="Temp")
    r = client.post("/api/dev/reset")
    assert r.status_code == 200 and set(r.json()["agents"]) == BASELINE_IDS
    assert {a["id"] for a in client.get("/api/agents").json()} == BASELINE_IDS
    assert client.get(f"/api/calls/{rec.call_id}").status_code == 404


# ---- bot mounting ---------------------------------------------------------------------


def test_bot_mounts_api_on_runner_app():
    from pipecat.runner.run import app as runner_app

    import bot  # noqa: F401
    from app.server import mount

    paths = runner_app.openapi()["paths"]
    assert "/api/health" in paths and "/api/dev/reset" in paths
    before = len(runner_app.routes)
    mount(runner_app)  # idempotent
    assert len(runner_app.routes) == before


def test_draft_bool_to_number_is_saved(client):
    agent_id = new_agent(client, name="Flags")
    config = client.get(f"/api/agents/{agent_id}").json()["draft"]["config"]
    r = client.put(f"/api/agents/{agent_id}/draft", json={"config": {**config, "meta": {"q": True}}})
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/agents/{agent_id}/draft/patch", json={"ops": [{"op": "replace", "path": "/meta/q", "value": 1}]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["diff"]["agent"]["meta"] == {"from": {"q": True}, "to": {"q": 1}}
    meta = client.get(f"/api/agents/{agent_id}").json()["draft"]["config"]["meta"]
    assert meta == {"q": 1} and meta["q"] is not True


def test_import_with_a_name_clash_is_refused(client):
    before = len(client.get("/api/agents").json())
    doc = minimal(name="Clash", global_edges=[{"function": "go_b", "description": "", "target": "b"}])
    r = client.post("/api/agents", json={"mode": "import", "config": doc})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "name_clash" and "go_b" in detail["message"]
    assert detail["message"].startswith("Not imported: ")
    assert len(client.get("/api/agents").json()) == before
    # The same agent without the clash imports.
    ok = minimal(name="Fine", global_edges=[{"function": "to_b", "description": "", "target": "b"}])
    assert client.post("/api/agents", json={"mode": "import", "config": ok}).status_code == 201


def test_diff_route_compares_two_configs(client):
    a = client.get("/api/agents/clinic_scheduler/json").json()
    b = {
        **a,
        "persona": a["persona"] + " Be brief.",
        "nodes": [n for n in a["nodes"] if n["name"] != a["nodes"][-1]["name"]],
    }
    r = client.post("/api/diff", json={"a": a, "b": b})
    assert r.status_code == 200
    d = r.json()["diff"]
    assert d["empty"] is False
    assert set(d["agent"]) == {"persona"}
    assert [s["name"] for s in d["steps"]["removed"]] == [a["nodes"][-1]["name"]]
    assert client.post("/api/diff", json={"a": a, "b": a}).json()["diff"]["empty"] is True
    assert client.post("/api/diff", json={"a": a, "b": {"nodes": "x"}}).status_code == 422
