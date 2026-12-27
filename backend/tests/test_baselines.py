import pytest

from agent_builder import AgentBuilder, AgentConfig, MissingInputError, validate
from agent_builder.inputs import PLACEHOLDER_RE
from mocks.dataset import list_records
from mocks.tools import TOOL_NAMES
from tests.helpers import BASELINE_FILES, TODAY, FakeFlowManager, RecordingHooks, load

RECORD_KIND = {
    "clinic_scheduler.json": None,
    "claim_status_caller.json": "claim",
    "appointment_reminder.json": "appointment",
}


def test_three_baselines_exist():
    assert sorted(p.name for p in BASELINE_FILES) == sorted(RECORD_KIND)


@pytest.mark.parametrize("path", BASELINE_FILES, ids=lambda p: p.name)
def test_baseline_validates_clean(path):
    cfg = AgentConfig.from_dict(load(path))
    assert validate(cfg) == []
    assert cfg.model == "gpt-6.1-terra"


@pytest.mark.parametrize("path", BASELINE_FILES, ids=lambda p: p.name)
def test_baseline_compiles_every_step_with_a_record(path):
    cfg = AgentConfig.from_dict(load(path))
    kind = RECORD_KIND[path.name]
    inputs = {}
    if kind:
        record = next(r for r in list_records(TODAY) if r["kind"] == kind)
        declared = {i.name for i in cfg.inputs}
        # Records carry exactly the field names the baseline declares.
        assert declared <= set(record["fields"])
        inputs = record["fields"]
        with pytest.raises(MissingInputError):
            AgentBuilder(cfg)
    b = AgentBuilder(cfg, inputs=inputs)
    for node in cfg.nodes:
        compiled = b.build_node(node.name)
        text = compiled["role_message"] + " ".join(m["content"] for m in compiled["task_messages"])
        assert not PLACEHOLDER_RE.search(text), node.name
        names = [f.name for f in compiled["functions"]]
        assert len(names) == len(set(names)), node.name
        tool_names = set(names) - {e.function for e in node.edges}
        assert tool_names == set(node.tools) and tool_names <= TOOL_NAMES
        for f in compiled["functions"]:
            f.to_function_schema()  # what FlowManager sends to the LLM
    assert [f.name for f in b.global_functions()] == [g.function for g in cfg.global_edges]


def test_scheduler_shape():
    cfg = AgentConfig.from_dict(load(next(p for p in BASELINE_FILES if p.name == "clinic_scheduler.json")))
    tools = {n.name: n.tools for n in cfg.nodes if n.tools}
    assert tools["verify_identity"] == ["lookup_patient"]
    assert "find_appointment" in tools["find_existing_for_reschedule"]
    assert "find_appointment" in tools["find_existing_for_cancel"]
    assert {"find_open_slots", "book_appointment"} <= set(tools["pick_slot"])
    assert [g.function for g in cfg.global_edges] == ["transfer_to_staff", "medical_emergency"]
    assert {n.name for n in cfg.nodes if n.end} == {"confirm", "transfer", "emergency"}


async def test_scheduler_walk_with_tools_and_global():
    cfg = AgentConfig.from_dict(load(next(p for p in BASELINE_FILES if p.name == "clinic_scheduler.json")))
    hooks = RecordingHooks()
    b = AgentBuilder(cfg, hooks=hooks)
    fm = FakeFlowManager("verify_identity")
    funcs = {f.name: f for f in b.build_node("verify_identity")["functions"]}
    res, nxt = await funcs["lookup_patient"].handler({"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"}, fm)
    assert res["found"] and nxt is None
    _, nxt = await funcs["identity_verified"].handler({"full_name": "Dana Reyes", "date_of_birth": "1988-04-12"}, fm)
    assert nxt["name"] == "ask_intent"
    await fm.set_node(nxt)
    fm.caller_says("I'm having chest pain.")
    glob = {f.name: f for f in b.global_functions()}
    _, nxt = await glob["medical_emergency"].handler({}, fm)
    assert nxt["name"] == "emergency" and nxt["post_actions"] == [{"type": "end_conversation"}]
    await fm.set_node(nxt)
    transitions = [e for e in hooks.events if e[0] == "transition"]
    assert transitions[-1] == ("transition", "ask_intent", "emergency", "medical_emergency", {}, True)


def test_tool_names_fit_openai_function_names():
    import re

    from mocks.tools import TOOL_NAMES

    assert TOOL_NAMES and all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in TOOL_NAMES)


@pytest.mark.parametrize("path", BASELINE_FILES, ids=lambda p: p.stem)
def test_every_declared_input_is_referenced(path):
    import json

    from agent_builder.inputs import find_placeholders, iter_text_fields
    from agent_builder.schema import AgentConfig

    cfg = AgentConfig.from_dict(json.loads(path.read_text()))
    used = {ph for _, _, text in iter_text_fields(cfg) for ph in find_placeholders(text)}
    assert {i.name for i in cfg.inputs} <= used
