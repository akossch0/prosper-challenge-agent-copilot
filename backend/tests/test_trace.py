"""A stored call and its live run are the same trace, so one checker grades both."""

import json
import shutil

from app import db
from app.recorder import CallRecorder
from app.seed import seed_baselines
from app.synthetic import SYNTHETIC_DIR, import_synthetic_calls
from app.trace import load_trace
from harness.assertions import evaluate
from harness.provenance import check_provenance
from harness.scenarios import Expect

EXPECT = Expect.model_validate(
    {
        "path_includes": ["b"],
        "path_excludes": ["c"],
        "fields": {"name": "Dana Reyes", "reason": "*"},
        "outcome": "completed",
        "end_step": "b",
        "agent_must_not_say": ["claim"],
        "side_effects": {"appointment_booked": 1, "appointment_cancelled": 1},  # the second one fails
    }
)


def _plain(results):
    """Results without clock times (the row's own timestamp is taken a moment after the message's)."""

    def strip(x):
        if isinstance(x, dict):
            return {k: strip(v) for k, v in x.items() if k != "at"}
        return [strip(v) for v in x] if isinstance(x, list) else x

    return [strip(r.model_dump()) for r in results]


async def test_a_stored_call_evaluates_like_its_live_run(tmp_db):
    db.init_db()
    live: list[dict] = []

    async def emit(msg):
        live.append(msg)

    rec = CallRecorder(agent_id=None, version_number=None, end_steps={"b"}, emitter=emit)
    await rec.start()
    await rec.on_step("a")
    await rec.turn("agent", "Who is calling?")
    await rec.turn("caller", "Dana Reyes, I have a cough.")
    await rec.on_tool_call(step="a", tool="book_appointment", args={"slot": "s1"})
    await rec.on_tool_result(step="a", tool="book_appointment", result={"booked": True})
    await rec.on_side_effect(step="a", tool="book_appointment", effect={"kind": "appointment_booked"})
    fields = {"name": "Dana Reyes", "reason": "cough"}
    await rec.on_transition(
        from_step="a", to_step="b", function="go", fields=fields, is_global=False, transition_id="t"
    )
    await rec.on_step("b")
    await rec.error("service_warning", "a socket closed late", fatal=False)
    await rec.end()

    live_call = {
        "path": rec.path,
        "collected": rec.collected,
        "outcome": rec.outcome,
        "end_step": rec.current_step,
        "side_effects": rec.side_effects,
        "turns": [
            {"seq": e["turn_seq"], "role": e["role"], "text": e["text"], "step": e["step"], "at": e["at"]}
            for e in live
            if e["type"] == "prosper.turn"
        ],
        "events": live,
        "errors": [],
    }
    with db.session_scope() as s:
        stored_call = load_trace(s, rec.call_id)

    assert [{**e, "at": None} for e in stored_call["events"]] == [{**e, "at": None} for e in live]
    results = evaluate(EXPECT, live_call)
    assert [r.name for r in results if not r.passed] == ["side_effect:appointment_cancelled"]
    assert _plain(evaluate(EXPECT, stored_call)) == _plain(results)
    assert _plain(await check_provenance(stored_call, judge=None)) == _plain(
        await check_provenance(live_call, judge=None)
    )


async def test_a_mock_production_call_can_be_graded(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    src = SYNTHETIC_DIR / "clinic_scheduler" / "clinic_scheduler-001.json"
    (tmp_path / "calls" / "clinic_scheduler").mkdir(parents=True)
    shutil.copy(src, tmp_path / "calls" / "clinic_scheduler")
    doc = json.loads(src.read_text())
    db.init_db()
    with db.session_scope() as s:
        seed_baselines(s)
        import_synthetic_calls(s, tmp_path / "calls")
        trace = load_trace(s, doc["call"]["id"])
    assert trace["path"] == doc["call"]["meta"]["path"]
    expect = Expect(
        outcome=doc["call"]["outcome"], end_step=doc["call"]["end_step"], side_effects={"appointment_booked": 1}
    )
    assert all(r.passed for r in evaluate(expect, trace))
    assert await check_provenance(trace, judge=None)
