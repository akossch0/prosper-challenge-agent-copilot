"""Tool side effects: mocks record them, the builder reports them, the recorder stores them."""

import pytest

from agent_builder import AgentBuilder
from mocks.dataset import new_dataset
from mocks.tools import effects_since, run_tool
from tests.helpers import TODAY, FakeFlowManager, RecordingHooks, minimal


@pytest.fixture
def ds():
    return new_dataset(TODAY)


async def _first_open_slot(ds):
    return (await run_tool("find_open_slots", ds, {}))["slots"][0]


async def test_reads_record_nothing(ds):
    await run_tool("lookup_patient", ds, {"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"})
    await run_tool("find_open_slots", ds, {})
    await run_tool("find_appointment", ds, {"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"})
    await run_tool("lookup_claim", ds, {"claim_number": "BC-7720-33914"})
    assert ds["effects"] == []


async def test_book_records_the_booked_appointment(ds):
    slot = await _first_open_slot(ds)
    # The tool result names the provider; the dataset row has its id.
    provider_id = next(x for x in ds["slots"] if x["slot_id"] == slot["slot_id"])["provider_id"]
    assert provider_id == "prov-grant"
    r = await run_tool("book_appointment", ds, {"patient_id": "pat-1004", "slot_id": slot["slot_id"], "reason": "flu"})
    assert ds["effects"] == [
        {
            "kind": "appointment_booked",
            "appointment_id": r["appointment"]["appointment_id"],
            "patient_id": "pat-1004",
            "slot_id": slot["slot_id"],
            "provider_id": provider_id,
            "date": slot["date"],
            "time": slot["time"],
            "reason": "flu",
        }
    ]


async def test_cancel_records_the_cancelled_appointment(ds):
    await run_tool("cancel_appointment", ds, {"appointment_id": "appt-5002", "reason": "conflict"})
    (effect,) = ds["effects"]
    assert effect["kind"] == "appointment_cancelled" and effect["appointment_id"] == "appt-5002"
    assert effect["patient_id"] == "pat-1002" and effect["reason"] == "conflict"
    # Cancelling again changes nothing, so it records nothing.
    await run_tool("cancel_appointment", ds, {"appointment_id": "appt-5002"})
    assert len(ds["effects"]) == 1


async def test_failed_writes_record_nothing(ds):
    slot = await _first_open_slot(ds)
    await run_tool("book_appointment", ds, {"patient_id": "nobody", "slot_id": slot["slot_id"]})
    await run_tool("book_appointment", ds, {"patient_id": "pat-1001", "slot_id": "nope"})
    await run_tool("cancel_appointment", ds, {"appointment_id": "nope"})
    assert ds["effects"] == []


def test_effects_are_per_call():
    a, b = new_dataset(TODAY), new_dataset(TODAY)
    a["effects"].append({"kind": "x"})
    assert b["effects"] == [] and new_dataset(TODAY)["effects"] == []
    assert effects_since(a, 0) == [{"kind": "x"}] and effects_since(a, 1) == []


async def test_builder_reports_side_effects_after_the_tool_result():
    hooks = RecordingHooks()
    doc = minimal()
    doc["nodes"][0]["tools"] = ["cancel_appointment", "lookup_patient"]
    b = AgentBuilder.from_dict(doc, hooks=hooks, dataset=new_dataset(TODAY))
    funcs = {f.name: f for f in b.build_initial_node()["functions"]}
    await funcs["lookup_patient"].handler(
        {"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"}, FakeFlowManager("a")
    )
    await funcs["cancel_appointment"].handler({"appointment_id": "appt-5001"}, FakeFlowManager("a"))
    kinds = [e[0] for e in hooks.events]
    assert kinds == ["tool_call", "tool_result", "tool_call", "tool_result", "side_effect"]
    _, step, tool, effect = hooks.events[-1]
    assert step == "a" and tool == "cancel_appointment"
    assert effect["kind"] == "appointment_cancelled" and effect["appointment_id"] == "appt-5001"


async def test_recorder_writes_event_and_call_meta(tmp_db):
    from app import db, store
    from app.recorder import CallRecorder

    db.init_db()
    emitted = []

    async def emit(msg):
        emitted.append(msg)

    rec = CallRecorder(agent_id=None, version_number=None, emitter=emit, end_steps={"b"})
    await rec.start()
    await rec.on_step("a")
    effect = {"kind": "appointment_booked", "appointment_id": "appt-6007", "patient_id": "pat-1004"}
    await rec.on_side_effect(step="a", tool="book_appointment", effect=effect)
    await rec.end()

    msg = next(m for m in emitted if m["type"] == "prosper.side_effect")
    assert msg["step"] == "a" and msg["tool"] == "book_appointment" and msg["appointment_id"] == "appt-6007"
    with db.session_scope() as s:
        detail = store.call_detail(s, rec.call_id)
    expected = [{"step": "a", "tool": "book_appointment", **effect}]
    assert detail["call"]["meta"]["side_effects"] == expected
    assert detail["side_effects"] == expected
    ev = next(e for e in detail["events"] if e["type"] == "side_effect")
    assert ev["data"] == {"tool": "book_appointment", **effect}
