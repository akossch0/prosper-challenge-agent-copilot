"""Contract: the response shapes the UI reads (frontend/src/types.ts, api.ts, trace.ts).

Each response is reduced to its shape (keys and value types; lists of event objects are
grouped by their `type`) and compared with tests/golden/api_shapes.json. A route move or
refactor that changes a key or a type fails here. After an intended change, regenerate:

    UPDATE_GOLDEN=1 uv run --directory backend pytest tests/test_api_shapes.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app import store
from app.db import session_scope
from app.models import Finding
from tests.helpers import fake_llm

GOLDEN = Path(__file__).parent / "golden" / "api_shapes.json"
SYNTHETIC_CALL = "clinic_scheduler"  # a sample of its synthetic calls is imported


def shape(value):
    """Keys and value types. Lists merge their items' shapes; typed objects group by type."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        if value and all(isinstance(v, dict) and isinstance(v.get("type"), str) for v in value):
            grouped: dict = {}
            for v in value:
                grouped.setdefault(f"type={v['type']}", []).append(shape(v))
            return {"[typed]": {k: _merge(vs) for k, vs in sorted(grouped.items())}}
        return [_merge([shape(v) for v in value])] if value else []
    if value is None:
        return "null"
    return type(value).__name__


def _merge(shapes: list):
    """One shape for a list's items: dicts union their keys, differing scalars become a|b."""
    if not shapes:
        return "empty"
    if all(isinstance(s, dict) for s in shapes):
        keys = sorted({k for s in shapes for k in s})
        return {k: _merge([s[k] for s in shapes if k in s]) for k in keys}
    if all(isinstance(s, list) for s in shapes):
        inner = [x for s in shapes for x in s]
        return [_merge(inner)] if inner else []
    seen = []
    for s in shapes:
        key = json.dumps(s, sort_keys=True)
        if key not in [json.dumps(x, sort_keys=True) for x in seen]:
            seen.append(s)
    if len(seen) == 1:
        return seen[0]
    if all(isinstance(s, str) for s in seen):
        return "|".join(sorted(set(seen)))
    return {"[oneof]": sorted(seen, key=lambda s: json.dumps(s, sort_keys=True))}


async def _record_live_call(agent_id: str) -> tuple[str, list[dict]]:
    """A call through the recorder as a compiled flow drives it; returns (call_id, live messages)."""
    from app.recorder import CallRecorder

    emitted: list[dict] = []

    async def emit(msg):
        emitted.append(msg)

    rec = CallRecorder(
        agent_id=agent_id,
        version_number=1,
        source="simulated",
        inputs={"x": "1"},
        model="gpt-6-luna",
        end_steps={"goodbye"},
        emitter=emit,
        scenario_id="tester",
    )
    await rec.start()
    await rec.on_step("greet")
    rec.agent_turn_started()
    await rec.turn("agent", "Hi there")
    await rec.turn("caller", "Hello")
    await rec.on_tool_call(step="greet", tool="lookup_patient", args={"full_name": "Dana"})
    await rec.on_tool_result(step="greet", tool="lookup_patient", result={"found": True})
    await rec.on_side_effect(
        step="greet", tool="book_appointment", effect={"kind": "appointment_booked", "appointment_id": "appt-1"}
    )
    await rec.on_transition(
        from_step="greet", to_step="goodbye", function="go", fields={"x": "y"}, is_global=False, transition_id="t1"
    )
    await rec.on_step("goodbye")
    await rec.error("llm_error", "something broke")
    await rec.end(flow_state={"x": "y"})
    return rec.call_id, emitted


@pytest.fixture
def full_client(tmp_db, tmp_path, monkeypatch):
    """The API with a sample of synthetic calls imported (2 per baseline)."""
    import shutil

    from fastapi.testclient import TestClient

    from app import synthetic
    from app.server import create_app

    root = tmp_path / "calls"
    for baseline in ("clinic_scheduler", "claim_status_caller", "appointment_reminder"):
        (root / baseline).mkdir(parents=True)
        for p in sorted((synthetic.SYNTHETIC_DIR / baseline).glob("*.json"))[:2]:
            shutil.copy(p, root / baseline / p.name)
    monkeypatch.setenv("DEV", "1")
    with TestClient(create_app()) as c:
        monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
        with session_scope() as s:
            assert synthetic.import_synthetic_calls(s, root) == 6
        yield c


def _collect(c, monkeypatch) -> dict:
    import asyncio

    out: dict = {}

    def get(name, path, status=200):
        r = c.get(path)
        assert r.status_code == status, (path, r.text)
        out[name] = shape(r.json())
        return r.json()

    def send(name, method, path, status=200, **kw):
        r = c.request(method, path, **kw)
        assert r.status_code == status, (path, r.text)
        out[name] = shape(r.json()) if r.content else None
        return r.json() if r.content else None

    # ---- meta
    get("GET /api/health", "/api/health")
    out["GET /api/schema/agent (top-level keys)"] = sorted(c.get("/api/schema/agent").json())
    get("GET /api/tools", "/api/tools")
    get("GET /api/records", "/api/records")
    cfg = c.get("/api/agents/clinic_scheduler/json").json()
    send("POST /api/validate", "POST", "/api/validate", json={"config": cfg})
    other = {**cfg, "persona": cfg["persona"] + " Be brief."}
    send("POST /api/diff", "POST", "/api/diff", json={"a": cfg, "b": other})

    # ---- agents and versions
    get("GET /api/agents", "/api/agents")
    get("GET /api/agents/{id}", "/api/agents/clinic_scheduler")
    new = send("POST /api/agents (blank)", "POST", "/api/agents", status=201, json={"mode": "blank"})
    aid = new["agent"]["id"]
    send("PATCH /api/agents/{id}", "PATCH", f"/api/agents/{aid}", json={"name": "Renamed"})
    send("PUT /api/agents/{id}/draft", "PUT", "/api/agents/clinic_scheduler/draft", json={"config": other})
    ops = [{"op": "replace", "path": "/persona", "value": "Short."}]
    send(
        "POST /api/agents/{id}/draft/patch",
        "POST",
        "/api/agents/clinic_scheduler/draft/patch",
        json={"ops": ops, "dry_run": True},
    )
    get("GET /api/agents/{id}/diff", "/api/agents/clinic_scheduler/diff")
    get("GET /api/agents/{id}/draft/edits", "/api/agents/clinic_scheduler/draft/edits")
    send("POST /api/agents/{id}/versions", "POST", "/api/agents/clinic_scheduler/versions", status=201)
    said = {"message": "Brief"}
    send("PATCH /api/agents/{id}/versions/{n}", "PATCH", "/api/agents/clinic_scheduler/versions/2", json=said)
    get("GET /api/agents/{id}/json", "/api/agents/clinic_scheduler/json?ref=1")
    get("GET /api/agents/{id}/versions", "/api/agents/clinic_scheduler/versions")
    get("GET /api/agents/{id}/versions/{n}", "/api/agents/clinic_scheduler/versions/1")
    send("POST /api/agents/{id}/versions/{n}/restore", "POST", "/api/agents/clinic_scheduler/versions/1/restore")
    send("POST /api/agents/{id}/versions (invalid)", "POST", f"/api/agents/{aid}/versions", status=422)
    get("GET /api/agents/{id} (404)", "/api/agents/nope", status=404)

    # ---- calls: imported synthetic, recorded live, the live messages themselves
    calls = get("GET /api/agents/{id}/calls", f"/api/agents/{SYNTHETIC_CALL}/calls")
    get("GET /api/calls/{id} (mock_production)", f"/api/calls/{calls[0]['id']}")
    call_id, live = asyncio.run(_record_live_call("clinic_scheduler"))
    out["live messages (RTVI server messages)"] = shape(live)
    get("GET /api/calls/{id} (recorded)", f"/api/calls/{call_id}")
    get("GET /api/dev/calls/{id}/trace", f"/api/dev/calls/{call_id}/trace")

    # ---- scenarios and batches
    get("GET /api/agents/{id}/scenarios", "/api/agents/appointment_reminder/scenarios")
    body = {"name": "S", "brief": "Confirm.", "record_id": "appointment-appt-5001", "expect": {"outcome": "confirmed"}}
    created = send(
        "POST /api/agents/{id}/scenarios", "POST", "/api/agents/appointment_reminder/scenarios", status=201, json=body
    )
    get("GET /api/scenarios/{id}", f"/api/scenarios/{created['id']}")
    send("PUT /api/scenarios/{id}", "PUT", f"/api/scenarios/{created['id']}", json=body)
    with session_scope() as s:
        batch = store.create_batch(s, [{"scenario_id": created["id"], "version": 1}], model="gpt-6-luna")
        batch_id = batch.id
    get("GET /api/batch-runs/{id}", f"/api/batch-runs/{batch_id}")
    send("DELETE /api/scenarios/{id}", "DELETE", f"/api/scenarios/{created['id']}", status=204)

    # ---- a text call (fake LLM), and a refused start
    from app import text_session

    monkeypatch.setattr(text_session, "create_llm", fake_llm(["Hello, this is the clinic.", "Thanks, noted."]))
    start = {"record_id": "appointment-appt-5001"}
    started = send(
        "POST /api/agents/{id}/text-calls", "POST", "/api/agents/appointment_reminder/text-calls", json=start
    )
    tid = started["call_id"]
    send("POST /api/text-calls/{id}/messages", "POST", f"/api/text-calls/{tid}/messages", json={"text": "Hi"})
    send("POST /api/text-calls/{id}/end", "POST", f"/api/text-calls/{tid}/end")
    get("GET /api/calls/{id} (text call)", f"/api/calls/{tid}")
    send(
        "POST /api/agents/{id}/text-calls (refused)",
        "POST",
        "/api/agents/appointment_reminder/text-calls",
        status=422,
        json={"record_id": "nope"},
    )

    _collect_copilot(monkeypatch, get, send)
    send("DELETE /api/agents/{id}", "DELETE", f"/api/agents/{aid}", status=204)
    return out


def _collect_copilot(monkeypatch, get, send) -> None:
    """The shapes the copilot's side of the UI reads."""
    import asyncio

    from copilot import gate, proposals
    from tests.helpers import fake_seed_calls

    agent = "/api/agents/clinic_scheduler"
    get("GET /api/agents/{id}/guidelines", f"{agent}/guidelines")
    send("POST /api/agents/{id}/notes", "POST", f"{agent}/notes", status=201, json={"text": "We close at 5."})
    get("GET /api/agents/{id}/notes", f"{agent}/notes")
    get("GET /api/agents/{id}/seeds", f"{agent}/seeds")
    get("GET /api/copilot/models", "/api/copilot/models")
    page = send("POST /api/agents/{id}/findings/run", "POST", f"{agent}/findings/run")
    assert page["last_run"]["calls"] == 2
    with session_scope() as s:  # two calls show no pattern; the shape comes from a row
        s.add(Finding(agent_id="clinic_scheduler", key="k", calls=[{"call_id": "c", "seq": 1}]))
    get("GET /api/agents/{id}/findings", f"{agent}/findings")
    chat = send("POST /api/agents/{id}/chats", "POST", f"{agent}/chats", status=201, json={})
    get("GET /api/chats/{id}", f"/api/chats/{chat['id']}")

    fake_seed_calls(monkeypatch, "clinic_scheduler").bad[("sd_move", "after")] = 1
    with session_scope() as s:
        row = proposals.create(
            s,
            "clinic_scheduler",
            kind="graph",
            title="T",
            ops=[{"op": "set_requires", "transition": "slot_selected", "tools": ["book_appointment"]}],
            seed_ids=["sd_move"],
            rule_ids=["rule_booked"],
            evidence=[{"call_id": "clinic_scheduler-001", "seq": 3, "note": "N"}],
            chat_id=chat["id"],
        )
        pid = proposals.finish(s, row.id).id
        proposals.begin_calls(s, pid)
    asyncio.run(gate.run(pid))
    get("GET /api/proposals/{id}", f"/api/proposals/{pid}")
    get("GET /api/agents/{id}/copilot", f"{agent}/copilot")
    send("POST /api/proposals/{id}/apply (not accepted)", "POST", f"/api/proposals/{pid}/apply", status=409)
    send("POST /api/proposals/{id}/apply", "POST", f"/api/proposals/{pid}/apply", json={"accept": ["calls_failed"]})
    get("GET /api/agents/{id}/versions (with a change)", f"{agent}/versions")
    get("GET /api/agents/{id}/versions/{n}/restore-check", f"{agent}/versions/1/restore-check")
    get("GET /api/agents/{id}/versions/{n}/breaks", f"{agent}/versions/2/breaks")
    send("POST /api/proposals/{id}/undo", "POST", f"/api/proposals/{pid}/undo")
    send(
        "PUT /api/agents/{id}/draft (stale)",
        "PUT",
        f"{agent}/draft",
        status=409,
        json={"config": {"name": "X"}, "base_revision": 1},
    )


def test_api_response_shapes_match_the_golden_file(full_client, monkeypatch):
    got = _collect(full_client, monkeypatch)
    if os.environ.get("UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
    want = json.loads(GOLDEN.read_text())
    for name in sorted(set(want) | set(got)):
        assert got.get(name) == want.get(name), f"shape changed: {name}"


def test_all_synthetic_calls_import_against_the_current_baselines(tmp_db, monkeypatch):
    """The demo data: every file imports onto the seeded agents."""
    from sqlmodel import func, select

    from app.db import reset_db
    from app.models import Call, Event
    from app.seed import seed_baselines
    from app.synthetic import import_synthetic_calls, synthetic_files

    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    files = len(synthetic_files())
    reset_db()
    with session_scope() as s:
        seed_baselines(s)
        assert import_synthetic_calls(s) == files
    with session_scope() as s:
        assert s.exec(select(func.count()).select_from(Call).where(Call.source == "mock_production")).one() == files
        steps = {
            a: {n["name"] for n in store.config_at(s, a, 1)["nodes"]}
            for a in ("clinic_scheduler", "claim_status_caller", "appointment_reminder")
        }
        for ev in s.exec(select(Event).where(Event.type == "transition")).all():
            call = s.get(Call, ev.call_id)
            assert ev.data["to"] in steps[call.agent_id] and ev.data["transition_id"], (ev.call_id, ev.data)
