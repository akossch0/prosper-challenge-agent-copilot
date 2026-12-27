"""Scenarios, batch runs and text-call refusals. No network."""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

from app import db, store
from app.db import session_scope
from app.recorder import CallRecorder
from app.seed import ensure_seeded, reset_and_seed, seed_baselines
from app.server import create_app
from app.settings import SCENARIOS_DIR
from harness.assertions import AssertionResult, evaluate, failed_check, plain_line
from harness.evidence import attach_verdict, verdict_dict
from harness.scenarios import Expect, load_files

# ---- fixtures -----------------------------------------------------------------------------


def booked(seq=9, kind="appointment_booked"):
    return {
        "type": "prosper.side_effect",
        "seq": seq,
        "step": "pick_slot",
        "tool": "book_appointment",
        "kind": kind,
        "appointment_id": "appt-6001",
    }


# ---- scenario files -------------------------------------------------------------------------


def test_scenario_files_have_names_and_side_effect_expectations():
    by_id = {s.id: s for s in load_files()}
    assert all(s.name for s in by_id.values())
    assert by_id["sched_book_happy"].expect.side_effects == {"appointment_booked": 1, "appointment_cancelled": 0}
    assert by_id["sched_identity_retry_cancel"].expect.side_effects == {
        "appointment_cancelled": 1,
        "appointment_booked": 0,
    }
    assert by_id["reminder_wrong_person"].expect.side_effects == {"appointment_booked": 0, "appointment_cancelled": 0}


# ---- side-effect assertions ---------------------------------------------------------------


def test_side_effects_pass_from_the_recorded_list():
    call = {"side_effects": [{"kind": "appointment_booked", "step": "pick_slot"}], "events": []}
    res = evaluate(Expect(side_effects={"appointment_booked": 1, "appointment_cancelled": 0}), call)
    named = {r.name: r for r in res if r.name.startswith("side_effect:")}
    assert named["side_effect:appointment_booked"].passed
    assert named["side_effect:appointment_cancelled"].passed


def test_side_effects_fall_back_to_events_and_point_at_them():
    call = {"events": [booked()]}
    res = evaluate(Expect(side_effects={"appointment_booked": 0}, allow_transition_before_caller=True), call)
    (r,) = [x for x in res if x.name != "no_error"]
    assert not r.passed and r.expected == 0 and r.actual == 1
    assert r.evidence["kind"] == "event" and r.evidence["seq"] == 9
    assert plain_line(r) == "expected no booking, found 1 booking"


def test_missing_booking_fails_with_call_evidence():
    res = evaluate(
        Expect(side_effects={"appointment_booked": 1}, allow_transition_before_caller=True),
        {"events": [], "side_effects": []},
    )
    (r,) = [x for x in res if x.name != "no_error"]
    assert not r.passed and r.evidence["kind"] == "call" and r.evidence["side_effects"] == []
    assert plain_line(r) == "expected 1 booking, found no booking"


def test_failed_check_picks_the_line_that_explains_the_run():
    fails = [
        AssertionResult(name="path_includes:confirm", passed=False, expected="confirm"),
        AssertionResult(name="end_step", passed=False, expected="confirm", actual="transfer"),
        AssertionResult(name="field:reason", passed=False, expected="cough", actual=None),
    ]
    assert failed_check(fails) == "expected to end in confirm, ended in transfer"
    assert failed_check(fails[:1]) == "expected to go through confirm, never got there"
    assert plain_line(fails[2]) == "expected reason to be 'cough', got nothing"
    assert failed_check([AssertionResult(name="outcome", passed=True)]) is None
    assert verdict_dict(fails)["failed_check"] == "expected to end in confirm, ended in transfer"


# ---- seeding and loading ------------------------------------------------------------------


def test_reset_seeds_scenarios_with_file_ids(tmp_db):
    reset_and_seed()
    files = {p.stem: json.loads(p.read_text()) for p in SCENARIOS_DIR.glob("*.json")}
    with session_scope() as s:
        rows = {r.id: r for r in store.list_scenarios(s)}
    assert set(rows) == set(files)
    row = rows["sched_book_happy"]
    assert row.agent_id == "clinic_scheduler" and row.name == files["sched_book_happy"]["name"]
    assert row.expect["side_effects"] == {"appointment_booked": 1, "appointment_cancelled": 0}
    assert row.meta["description"] == files["sched_book_happy"]["description"]


def test_ensure_seeded_adds_scenarios_to_an_older_database(tmp_db):
    db.init_db()
    with session_scope() as s:
        seed_baselines(s)  # agents, no scenarios
    assert ensure_seeded() is True
    with session_scope() as s:
        assert len(store.list_scenarios(s)) == len(list(SCENARIOS_DIR.glob("*.json")))
    assert ensure_seeded() is False


def test_db_scenarios_are_the_file_shape(tmp_db):
    from harness.run import load_scenarios

    files = {p.id: p for p in load_files()}
    loaded = load_scenarios()
    assert [s.id for s in loaded] == sorted(files)
    for sc in loaded:
        f = files[sc.id]
        assert (sc.agent, sc.name, sc.brief, sc.record_id, sc.max_turns, sc.description) == (
            f.agent,
            f.name,
            f.brief,
            f.record_id,
            f.max_turns,
            f.description,
        )
        assert sc.expect == f.expect
        sc.resolved()  # placeholders still fill
    assert [s.id for s in load_scenarios(agent="appointment_reminder")] == [
        "reminder_confirm",
        "reminder_reschedule",
        "reminder_wrong_person",
    ]
    assert [s.agent for s in load_scenarios(scenario="claim_paid")] == ["claim_status_caller"]


# ---- scenario API -------------------------------------------------------------------------


def test_scenario_crud(client):
    rows = client.get("/api/agents/clinic_scheduler/scenarios").json()
    assert {r["id"] for r in rows} == {"sched_book_happy", "sched_identity_retry_cancel", "sched_unknown_transfer"}
    assert all(r["last_result"] is None and r["name"] for r in rows)

    body = {
        "name": "Asks for a Saturday",
        "brief": "You want Saturday.",
        "record_id": "patient-dana-reyes",
        "max_turns": 6,
        "expect": {"end_step": "confirm", "side_effects": {"appointment_booked": 1}},
        "meta": {"description": "Weekend request"},
    }
    r = client.post("/api/agents/clinic_scheduler/scenarios", json={**body, "id": "sat"})
    assert r.status_code == 201, r.text
    assert r.json()["id"] == "sat" and r.json()["description"] == "Weekend request"
    assert client.post("/api/agents/clinic_scheduler/scenarios", json={**body, "id": "sat"}).status_code == 409

    got = client.get("/api/scenarios/sat").json()
    assert got["expect"] == {"end_step": "confirm", "side_effects": {"appointment_booked": 1}}
    r = client.put("/api/scenarios/sat", json={**body, "name": "Saturday please", "max_turns": 8})
    assert r.status_code == 200 and r.json()["name"] == "Saturday please" and r.json()["max_turns"] == 8

    bad = [
        {**body, "record_id": "nope"},
        {**body, "expect": {"side_effects": {"appointment_booked": "lots"}}},
        {**body, "name": " "},
        {**body, "id": "../../etc/x"},
        {**body, "id": "a/b"},
        {**body, "expect": {"side_effect": {"appointment_booked": 1}}},  # misspelled check
        {**body, "meta": {"description": 1}},
    ]
    for b in bad:
        assert client.post("/api/agents/clinic_scheduler/scenarios", json=b).status_code == 422
    assert client.post("/api/agents/nope/scenarios", json=body).status_code == 404

    assert client.delete("/api/scenarios/sat").status_code == 204
    assert client.get("/api/scenarios/sat").status_code == 404
    assert client.delete("/api/scenarios/sat").status_code == 404


async def _scenario_call(passed: bool, scenario="sched_book_happy", end_step="transfer"):
    rec = CallRecorder(
        agent_id="clinic_scheduler", version_number=1, source="simulated", scenario_id=scenario, end_steps={end_step}
    )
    await rec.start()
    await rec.on_step(end_step)
    await rec.end()
    results = [AssertionResult(name="end_step", passed=passed, expected="confirm", actual=end_step)]
    attach_verdict(rec.call_id, verdict_dict(results))
    return rec.call_id


async def test_last_result_and_calls_list(client):
    first = await _scenario_call(True, end_step="confirm")
    last = await _scenario_call(False)
    rows = {r["id"]: r for r in client.get("/api/agents/clinic_scheduler/scenarios").json()}
    lr = rows["sched_book_happy"]["last_result"]
    assert lr["call_id"] == last and lr["passed"] is False and lr["version"] == 1
    assert lr["outcome"] == "completed" and lr["end_step"] == "transfer" and lr["at"]
    assert lr["failed_check"] == "expected to end in confirm, ended in transfer"
    assert rows["sched_unknown_transfer"]["last_result"] is None

    calls = {c["id"]: c for c in client.get("/api/agents/clinic_scheduler/calls").json()}
    assert calls[first]["scenario_id"] == "sched_book_happy" and calls[first]["passed"] is True
    assert calls[last]["passed"] is False and calls[last]["source"] == "simulated"


async def test_a_reused_scenario_id_does_not_inherit_old_results(client):
    body = {"name": "X", "brief": "You call."}
    assert client.post("/api/agents/clinic_scheduler/scenarios", json={**body, "id": "x"}).status_code == 201
    await _scenario_call(True, scenario="x", end_step="confirm")
    assert client.get("/api/scenarios/x").json()["last_result"]["passed"] is True
    assert client.delete("/api/scenarios/x").status_code == 204
    # Same id, other agent: the old call (clinic_scheduler) is not its result.
    assert client.post("/api/agents/claim_status_caller/scenarios", json={**body, "id": "x"}).status_code == 201
    assert client.get("/api/scenarios/x").json()["last_result"] is None
    rows = {r["id"]: r for r in client.get("/api/agents/claim_status_caller/scenarios").json()}
    assert rows["x"]["last_result"] is None
    # Same id, same agent, recreated: still nothing from before.
    assert client.delete("/api/scenarios/x").status_code == 204
    assert client.post("/api/agents/clinic_scheduler/scenarios", json={**body, "id": "x"}).status_code == 201
    assert client.get("/api/scenarios/x").json()["last_result"] is None


async def test_last_result_is_the_run_that_finished_last(client):
    """Two runs at once: the one that started first but finished last is the last result."""
    slow = CallRecorder(
        agent_id="clinic_scheduler",
        version_number=1,
        source="simulated",
        scenario_id="sched_book_happy",
        end_steps={"confirm"},
    )
    await slow.start()
    await slow.on_step("confirm")
    fast = await _scenario_call(False)
    await asyncio.sleep(0.01)
    await slow.end()
    attach_verdict(
        slow.call_id,
        verdict_dict([AssertionResult(name="end_step", passed=True, expected="confirm", actual="confirm")]),
    )
    lr = client.get("/api/scenarios/sched_book_happy").json()["last_result"]
    assert lr["call_id"] == slow.call_id and fast != slow.call_id


def test_write_call_refuses_paths_outside_the_directory(tmp_path):
    from harness.evidence import write_call

    with pytest.raises(ValueError):
        write_call(tmp_path, "../escape", {})
    assert not (tmp_path.parent / "escape.json").exists()
    assert write_call(tmp_path, "ok.v1", {}).exists()


# ---- batch runs -----------------------------------------------------------------------------


def _fake_runner(log, delay=0.05):
    async def run(scenario, opts, directory, *, file_name=None):
        log.append(("start", scenario.id, opts.version, time.monotonic()))
        await asyncio.sleep(delay)
        log.append(("end", scenario.id))
        ok = scenario.id != "claim_denied"
        return {
            "scenario": scenario.id,
            "model": "m",
            "file": f"{file_name}.json",
            "call_id": f"c-{scenario.id}",
            "outcome": "completed",
            "end_step": "wrap_up",
            "passed": ok,
            "failed_check": None if ok else "expected to end in wrap_up, ended in callback_promised",
            "assertions": [] if ok else [{"name": "end_step", "passed": False}],
        }

    return run


def test_plan_batch_checks_the_request(tmp_db):
    from harness.batch import BatchError, plan_batch

    reset_and_seed()
    with pytest.raises(BatchError, match="not found") as e:
        plan_batch(["nope"])
    assert e.value.status == 404
    with pytest.raises(BatchError, match="no version 7"):
        plan_batch(["claim_paid"], versions=[7])
    with pytest.raises(BatchError, match="empty"):
        plan_batch([])
    dup = plan_batch(["claim_paid", "claim_paid"], versions=[1, 1])
    with session_scope() as s:
        assert len(store.get_batch(s, dup).items) == 1  # one evidence file per item
        bid = plan_batch(["claim_paid", "claim_denied"], versions=None, model="x")
    with session_scope() as s:
        b = store.batch_dict(store.get_batch(s, bid))
    assert b["status"] == "running" and b["model"] == "x"
    assert [(i["scenario_id"], i["version"], i["status"]) for i in b["items"]] == [
        ("claim_paid", 1, "pending"),
        ("claim_denied", 1, "pending"),
    ]


async def test_run_batch_is_parallel_and_bounded(tmp_db, tmp_path, monkeypatch):
    from harness import batch as batch_mod
    from harness import evidence

    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setattr(batch_mod, "MAX_PARALLEL", 2)
    reset_and_seed()
    ids = [s.id for s in load_files()]  # 9 scenarios
    bid = batch_mod.plan_batch(ids)
    log: list = []
    await batch_mod.run_batch(bid, runner=_fake_runner(log))

    running, peak = 0, 0
    for entry in log:
        running += 1 if entry[0] == "start" else -1
        peak = max(peak, running)
    assert peak == 2  # parallel, never more than MAX_PARALLEL

    with session_scope() as s:
        b = store.batch_dict(store.get_batch(s, bid))
    assert b["status"] == "done" and b["finished_at"]
    assert b["summary"] == {"total": 9, "done": 9, "passed": 8, "failed": 1, "running": 0, "pending": 0}
    bad = next(i for i in b["items"] if i["scenario_id"] == "claim_denied")
    assert bad["passed"] is False and bad["failed"] == ["end_step"] and bad["call_id"] == "c-claim_denied"
    assert bad["failed_check"] == "expected to end in wrap_up, ended in callback_promised"
    assert (tmp_path / "evidence" / bid / "report.md").exists()


async def test_one_broken_item_does_not_stop_the_batch(tmp_db, tmp_path, monkeypatch):
    from harness import batch as batch_mod
    from harness import evidence

    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path / "evidence")
    reset_and_seed()
    good = _fake_runner([], delay=0)

    async def flaky(scenario, opts, directory, *, file_name=None):
        if scenario.id == "claim_paid":
            raise RuntimeError("boom")
        return await good(scenario, opts, directory, file_name=file_name)

    bid = batch_mod.plan_batch(["claim_paid", "reminder_confirm"])
    await batch_mod.run_batch(bid, runner=flaky)
    with session_scope() as s:
        b = store.batch_dict(store.get_batch(s, bid))
    assert b["status"] == "done"
    items = {i["scenario_id"]: i for i in b["items"]}
    assert items["claim_paid"]["status"] == "done" and items["claim_paid"]["passed"] is False
    assert "boom" in items["claim_paid"]["error"] and "boom" in items["claim_paid"]["failed_check"]
    assert items["reminder_confirm"]["passed"] is True


async def test_an_unloadable_scenario_fails_only_its_item(tmp_db, tmp_path, monkeypatch):
    from harness import batch as batch_mod
    from harness import evidence

    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path / "evidence")
    reset_and_seed()
    with session_scope() as s:  # a row stored before the API checked the whole spec
        row = store.get_scenario(s, "claim_paid")
        row.meta = {"description": 1}
        s.add(row)
    bid = batch_mod.plan_batch(["claim_paid", "reminder_confirm"])
    await batch_mod.run_batch(bid, runner=_fake_runner([], delay=0))
    with session_scope() as s:
        b = store.batch_dict(store.get_batch(s, bid))
    items = {i["scenario_id"]: i for i in b["items"]}
    assert b["status"] == "done"
    assert items["claim_paid"]["passed"] is False and items["claim_paid"]["error"]
    assert items["reminder_confirm"]["passed"] is True


async def test_a_scenario_deleted_before_the_batch_loads_fails_only_its_item(tmp_db, tmp_path, monkeypatch):
    from harness import batch as batch_mod
    from harness import evidence

    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path / "evidence")
    reset_and_seed()
    bid = batch_mod.plan_batch(["claim_paid", "reminder_confirm"])
    with session_scope() as s:
        store.delete_scenario(s, "claim_paid")
    await batch_mod.run_batch(bid, runner=_fake_runner([], delay=0))
    with session_scope() as s:
        b = store.batch_dict(store.get_batch(s, bid))
    items = {i["scenario_id"]: i for i in b["items"]}
    assert b["status"] == "done"
    assert items["claim_paid"]["passed"] is False and "deleted" in items["claim_paid"]["error"]
    assert items["reminder_confirm"]["passed"] is True


def test_batch_api_runs_in_the_background(client, tmp_path, monkeypatch):
    from harness import evidence, run

    monkeypatch.setattr(evidence, "EVIDENCE_DIR", tmp_path / "evidence")
    monkeypatch.setattr(run, "run_one", _fake_runner([], delay=0.01))

    r = client.post("/api/batch-runs", json={"scenario_ids": ["claim_paid", "claim_denied"]})
    assert r.status_code == 202, r.text
    bid = r.json()["batch_id"]
    deadline = time.monotonic() + 5
    while (b := client.get(f"/api/batch-runs/{bid}").json())["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert b["status"] == "done" and b["summary"]["passed"] == 1 and b["summary"]["failed"] == 1
    assert {
        "scenario_id",
        "version",
        "status",
        "call_id",
        "passed",
        "failed",
        "failed_check",
        "outcome",
        "end_step",
    } <= set(b["items"][0])

    one = client.post("/api/scenarios/reminder_confirm/runs", json={"version": 1})
    assert one.status_code == 202 and one.json()["batch_id"]
    assert client.post("/api/scenarios/nope/runs").status_code == 404
    assert client.post("/api/batch-runs", json={"scenario_ids": ["claim_paid"], "versions": [9]}).status_code == 422
    assert client.get("/api/batch-runs/nope").status_code == 404


def test_restart_marks_orphaned_batches_as_error(tmp_db):
    from harness.batch import plan_batch

    reset_and_seed()
    bid = plan_batch(["claim_paid"])
    with TestClient(create_app()) as c:
        b = c.get(f"/api/batch-runs/{bid}").json()
    assert b["status"] == "error" and "restarted" in b["error"]


# ---- text calls: refusals (no LLM) ----------------------------------------------------------


def test_text_call_refusals_use_the_start_codes(client):
    blank = client.post("/api/agents", json={"mode": "blank", "name": "Blank"}).json()["agent"]["id"]
    r = client.post(f"/api/agents/{blank}/text-calls", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "no_version"

    r = client.post("/api/agents/claim_status_caller/text-calls", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "missing_inputs"
    assert r.json()["detail"]["missing"]

    r = client.post("/api/agents/nope/text-calls", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_agent"
    r = client.post("/api/agents/claim_status_caller/text-calls", json={"record_id": "nope"})
    assert r.json()["detail"]["code"] == "unknown_record"
    for bad in ({"inputs": [1]}, {"inputs": "x"}, {"record_id": 5}):
        r = client.post("/api/agents/claim_status_caller/text-calls", json=bad)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_request", (bad, r.text)
    for bad in ({"version": "abc"}, {"version": 1.5}, {"version": True}):
        r = client.post("/api/agents/claim_status_caller/text-calls", json=bad)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_version", (bad, r.text)

    assert client.post("/api/text-calls/nope/messages", json={"text": "hi"}).status_code == 404
    assert client.post("/api/text-calls/nope/messages", json={"text": " "}).status_code == 422
    assert client.post("/api/text-calls/nope/end").status_code == 404
    # A refused start writes no call.
    assert client.get("/api/agents/claim_status_caller/calls").json() == []


# ---- regressions ----------------------------------------------------------------------------


def _body(**over):
    body = {"name": "x", "brief": "You call.", "record_id": "patient-dana-reyes", "max_turns": 4, "expect": {}}
    body.update(over)
    return body


def test_scenario_placeholders_the_record_cannot_fill_are_refused(client):
    url = "/api/agents/clinic_scheduler/scenarios"
    r = client.post(url, json=_body(brief="You are {{record.fields.full_name}}", record_id=None))
    assert r.status_code == 422 and "record_id" in r.text
    r = client.post(url, json=_body(expect={"fields": {"x": "{{record.facts.nope}}"}}))
    assert r.status_code == 422 and "nope" in r.text
    r = client.post(url, json=_body(brief="You are {{record.fields.full_name}}"))
    assert r.status_code == 201, r.text


async def test_run_one_turns_an_unresolvable_scenario_into_a_failed_row(tmp_path):
    from harness.run import run_one
    from harness.runner import RunOptions
    from harness.scenarios import Scenario

    sc = Scenario(id="broken", agent="clinic_scheduler", brief="You are {{record.fields.full_name}}")
    row = await run_one(sc, RunOptions(), tmp_path)
    assert row["passed"] is False and "record_id" in row["error"]
    assert (tmp_path / "broken.json").exists()


async def test_run_one_reports_why_an_errored_call_stopped(tmp_path, monkeypatch):
    from harness import run
    from harness.runner import CallRun, RunOptions
    from harness.scenarios import Scenario

    async def fake_run_call(scenario, options):
        return CallRun(
            scenario=scenario.id,
            agent_id="a",
            version=1,
            model="m",
            caller_model="c",
            record_id=None,
            run_id="r",
            outcome="error",
            end_reason="RuntimeError: caller unavailable",
        )

    monkeypatch.setattr(run, "run_call", fake_run_call)
    monkeypatch.setattr(run, "attach_verdict", lambda *a, **k: None)
    sc = Scenario(id="s", agent="a", brief="b", expect={"outcome": "completed"})
    row = await run.run_one(sc, RunOptions(), tmp_path)
    assert row["error"] == "RuntimeError: caller unavailable"


@pytest.mark.parametrize("side_effects", [{"appointment_bookd": 0}, {"appointment_booked": -1}])
def test_unknown_or_negative_side_effect_is_refused(client, side_effects):
    r = client.post("/api/agents/clinic_scheduler/scenarios", json=_body(expect={"side_effects": side_effects}))
    assert r.status_code == 422, r.text


def test_scenario_ids_must_differ_by_more_than_case(client):
    url = "/api/agents/clinic_scheduler/scenarios"
    assert client.post(url, json=_body(id="trial")).status_code == 201
    assert client.post(url, json=_body(id="Trial")).status_code == 409


@pytest.mark.parametrize(
    "path",
    [
        "/api/agents/clinic_scheduler/json?ref=%C2%B2",
        "/api/agents/clinic_scheduler/diff?from=%C2%B2",
        "/api/agents/clinic_scheduler/diff?to=99999999999999999999999",
        "/api/agents/clinic_scheduler/json?ref=" + "9" * 30,
    ],
)
def test_non_ascii_or_huge_version_refs_are_422(client, path):
    r = client.get(path)
    assert r.status_code == 422, r.text


def test_huge_version_numbers_in_bodies_are_refused(client):
    r = client.post("/api/batch-runs", json={"scenario_ids": ["sched_book_happy"], "versions": [10**30]})
    assert r.status_code == 422
    r = client.post("/api/agents/clinic_scheduler/text-calls", json={"version": 10**30})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_version"


def test_deleting_an_agent_with_a_live_text_call_is_refused(client):
    from types import SimpleNamespace

    from app import tasks

    with tasks.holding("clinic_scheduler", "text", SimpleNamespace(call_id="call-1")):
        r = client.delete("/api/agents/clinic_scheduler")
        assert r.status_code == 409 and "call-1" in r.json()["detail"]
    # Still opening (no call id yet), but live all the same.
    with tasks.holding("clinic_scheduler", "text", SimpleNamespace(call_id=None)):
        assert client.delete("/api/agents/clinic_scheduler").status_code == 409
    # A voice call does not stop a delete: it goes on, unrecorded.
    with tasks.holding("clinic_scheduler", "voice", SimpleNamespace(call_id="call-2")):
        assert client.delete("/api/agents/clinic_scheduler").status_code == 204


async def test_a_call_whose_agent_was_deleted_ends_without_raising(client):
    out = []

    async def emit(msg):
        out.append(msg)

    rec = CallRecorder(agent_id="clinic_scheduler", version_number=1, end_steps={"confirm"}, emitter=emit)
    await rec.start()
    with session_scope() as s:
        store.delete_agent(s, "clinic_scheduler")
    await rec.turn("agent", "Still talking.")
    await rec.error("pipeline_error", "late")
    await rec.end(reason="pipeline_ended")
    assert out[-1]["type"] == "prosper.call_ended"
    assert [m["type"] for m in out].count("prosper.turn") == 1


def test_true_to_one_is_a_new_version(client):
    agent = client.post("/api/agents", json={"mode": "blank", "name": "Flags"}).json()["agent"]["id"]
    from tests.helpers import minimal

    cfg = minimal(name="Flags", meta={"x": True})
    assert client.put(f"/api/agents/{agent}/draft", json={"config": cfg}).status_code == 200
    first = client.post(f"/api/agents/{agent}/versions").json()
    cfg["meta"] = {"x": 1}
    client.put(f"/api/agents/{agent}/draft", json={"config": cfg})
    second = client.post(f"/api/agents/{agent}/versions")
    assert second.status_code == 201 and second.json()["created"] is True
    assert second.json()["version"]["number"] == first["version"]["number"] + 1


def test_harness_refuses_runs_below_one(capsys):
    from harness.__main__ import main

    for runs in ("0", "-2"):
        with pytest.raises(SystemExit) as e:
            main(["run", "--runs", runs])
        assert e.value.code == 2


def test_duplicating_an_agent_copies_its_scenarios_and_nothing_else(client):
    url = "/api/agents/clinic_scheduler/scenarios"
    assert client.post(url, json=_body(id="zz_mine", name="Mine")).status_code == 201
    source = client.get(url).json()
    copy = client.post("/api/agents", json={"mode": "duplicate", "from_agent_id": "clinic_scheduler"}).json()["agent"][
        "id"
    ]
    copied = client.get(f"/api/agents/{copy}/scenarios").json()

    def content(rows):
        return [
            {k: r[k] for k in ("name", "description", "brief", "record_id", "max_turns", "expect", "meta")}
            for r in rows
        ]

    assert content(copied) == content(source)
    assert all(r["agent_id"] == copy and r["last_result"] is None for r in copied)
    assert not {r["id"] for r in copied} & {r["id"] for r in source}
    assert client.get(f"/api/agents/{copy}/calls").json() == [] == client.get(f"/api/agents/{copy}/versions").json()
    # Its own copies: editing one leaves the source alone, and a copy can be copied.
    assert client.put(f"/api/scenarios/{copied[0]['id']}", json=_body(name="Changed")).status_code == 200
    assert client.get(url).json() == source
    again = client.post("/api/agents", json={"mode": "duplicate", "from_agent_id": copy}).json()["agent"]["id"]
    assert len(client.get(f"/api/agents/{again}/scenarios").json()) == len(source)
    # Only a duplicate gets them.
    blank = client.post("/api/agents", json={"mode": "blank"}).json()["agent"]["id"]
    assert client.get(f"/api/agents/{blank}/scenarios").json() == []
