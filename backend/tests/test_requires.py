"""`requires` on a transition: which tools must have succeeded before it can be taken."""

from agent_builder import AgentConfig, compile_agent
from agent_builder.diff import diff
from agent_builder.patch import patch_agent
from mocks.dataset import new_dataset
from mocks.tools import TOOLS, run_tool, tool_succeeded
from tests.helpers import BASELINES, TODAY, FakeFlowManager, RecordingHooks, load, minimal


def gated(requires=("lookup_patient",)) -> dict:
    doc = minimal()
    doc["nodes"][0]["tools"] = ["lookup_patient", "find_open_slots"]
    doc["nodes"][0]["edges"][0].update(requires=list(requires), properties={}, required=[])
    doc["nodes"][0]["edges"].append({"function": "again", "description": "Retry.", "target": "a"})
    return doc


async def start(doc, **kwargs):
    hooks = RecordingHooks()
    compiled = compile_agent(doc, hooks=hooks, dataset=new_dataset(TODAY), **kwargs)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    return {f.name: f for f in compiled.initial_node["functions"]}, fm, hooks


def a_patient() -> dict:
    p = new_dataset(TODAY)["patients"][0]
    return {"full_name": p["full_name"], "date_of_birth": p["date_of_birth"]}


# ---- what success means ------------------------------------------------------------------


async def test_every_tool_says_when_it_succeeded():
    ds = new_dataset(TODAY)
    p = a_patient()
    slot = next(s["slot_id"] for s in ds["slots"] if s["available"])
    appt = next(a["appointment_id"] for a in ds["appointments"] if a["status"] == "scheduled")
    patient_id = ds["patients"][0]["patient_id"]
    good = {
        "lookup_patient": p,
        "find_open_slots": {"preferred_day": "any"},
        "book_appointment": {"patient_id": patient_id, "slot_id": slot},
        "cancel_appointment": {"appointment_id": appt},
        "lookup_claim": {"claim_number": ds["claims"][0]["claim_number"]},
    }
    for name, args in good.items():
        assert tool_succeeded(name, await run_tool(name, ds, args)), name
    bad = {
        "lookup_patient": {**p, "date_of_birth": "1901-01-01"},
        "find_appointment": {**p, "date_of_birth": "1901-01-01"},
        "book_appointment": {"patient_id": patient_id, "slot_id": slot},  # taken above
        "cancel_appointment": {"appointment_id": "appt-nope"},
        "lookup_claim": {"claim_number": "nope"},
    }
    for name, args in bad.items():
        assert not tool_succeeded(name, await run_tool(name, ds, args)), name
    assert not tool_succeeded("lookup_patient", await run_tool("lookup_patient", ds, {}))  # missing values
    assert not tool_succeeded("no_such_tool", {"found": True})
    assert not tool_succeeded("find_open_slots", {"slots": [], "count": 0})
    assert all(t.success for t in TOOLS.values())


# ---- runtime -----------------------------------------------------------------------------


async def test_refused_until_the_tool_succeeded_with_a_reason_that_names_it():
    funcs, fm, hooks = await start(gated())
    fm.caller_says("I'm Dana.")
    result, nxt = await funcs["go_b"].handler({}, fm)
    assert nxt is None and result["status"] == "refused" and "lookup_patient" in result["reason"]
    # A call that ran but found nothing is not a success.
    await funcs["lookup_patient"].handler({"full_name": "Nobody", "date_of_birth": "1990-01-01"}, fm)
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "refused"
    assert hooks.refusals == [("a", "go_b", "needs_tool", ["lookup_patient"])] * 2
    await funcs["lookup_patient"].handler(a_patient(), fm)
    result, nxt = await funcs["go_b"].handler({}, fm)
    assert result["status"] == "success" and nxt["name"] == "b"


async def test_all_required_tools_are_needed():
    funcs, fm, hooks = await start(gated(["lookup_patient", "find_open_slots"]))
    fm.caller_says("Hi.")
    await funcs["lookup_patient"].handler(a_patient(), fm)
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "refused"
    assert hooks.refusals[-1][3] == ["find_open_slots"]
    await funcs["find_open_slots"].handler({}, fm)
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "success"


async def test_a_succeeded_tool_stands_in_for_new_words_but_only_on_its_own_transition():
    """A caller who says everything at once must not be asked again."""
    funcs, fm, hooks = await start(gated())  # they spoke before this step began, and not since
    await funcs["lookup_patient"].handler(a_patient(), fm)
    result, _ = await funcs["again"].handler({}, fm)
    assert result["status"] == "refused" and "Ask first" in result["reason"]
    assert hooks.refusals[-1][2] == "needs_answer"
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "success"


async def test_nobody_has_spoken_yet_still_refuses():
    funcs, fm, _ = await start(gated())
    fm.messages.clear()
    await funcs["lookup_patient"].handler(a_patient(), fm)
    result, _ = await funcs["go_b"].handler({}, fm)
    assert result["status"] == "refused" and "Wait for their answer" in result["reason"]


async def test_a_retry_starts_the_tools_over():
    funcs, fm, _ = await start(gated())
    fm.caller_says("Dana Reyes.")
    await funcs["lookup_patient"].handler(a_patient(), fm)
    _, nxt = await funcs["again"].handler({}, fm)
    await fm.set_node(nxt)
    funcs = {f.name: f for f in nxt["functions"]}
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "refused"


async def test_the_model_is_told_up_front():
    funcs, _, _ = await start(gated())
    assert "Only works after lookup_patient succeeded in this step." in funcs["go_b"].description
    assert "Only works" not in funcs["again"].description


async def test_talkative_caller_gets_through_identity_on_the_seeded_agent():
    doc = load(BASELINES / "clinic_scheduler.json")
    hooks = RecordingHooks()
    compiled = compile_agent(doc, hooks=hooks, dataset=new_dataset(TODAY))
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    fm.caller_says("Hi, a patient here with name and birthday, I need a check-up.")
    _, nxt = await compiled.initial_node["functions"][0].handler({}, fm)
    await fm.set_node(nxt)
    funcs = {f.name: f for f in nxt["functions"]}
    await funcs["lookup_patient"].handler(a_patient(), fm)
    result, nxt = await funcs["identity_verified"].handler(a_patient(), fm)
    assert result["status"] == "success" and nxt["name"] == "ask_intent"
    assert hooks.refusals == []


# ---- diff and patch -------------------------------------------------------------------


def test_old_documents_load_without_it_and_a_patch_shows_in_the_diff():
    before = AgentConfig.from_dict(gated([]))
    assert before.nodes[0].edges[0].requires == []
    result = patch_agent(before, [{"op": "replace", "path": "/nodes/0/edges/0/requires", "value": ["lookup_patient"]}])
    assert result.diff["transitions"]["changed"][0]["fields"] == ["requires"]
    assert result.diff == diff(before, result.config)
