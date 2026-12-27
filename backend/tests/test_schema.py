import pytest
from pydantic import ValidationError

from agent_builder import AgentBuilder, AgentConfig, agent_json_schema
from agent_builder.schema import DEFAULT_MODEL, DEFAULT_VOICE_ID
from tests.helpers import BACKEND, load

EXAMPLE = BACKEND / "example_flow.json"


def test_example_flow_loads_unchanged():
    data = load(EXAMPLE)
    cfg = AgentConfig.from_dict(data)
    assert cfg.name == "Prosper Scheduler"
    assert cfg.initial_node == "greeting"
    assert [n.name for n in cfg.nodes] == ["greeting", "collect_details", "offer_times", "confirm"]
    assert cfg.model == "gpt-4o"
    # New fields default empty.
    assert cfg.global_edges == [] and cfg.inputs == []
    assert all(n.tools == [] for n in cfg.nodes)
    assert cfg.nodes[-1].end is True
    edge = cfg.nodes[0].edges[0]
    assert edge.function == "choose_intent" and edge.required == ["intent"]
    assert cfg.nodes[0].task_messages[0].role == "developer"


def test_builder_from_json_and_from_dict_still_work():
    b = AgentBuilder.from_json(EXAMPLE)
    node = b.build_initial_node()
    assert node["name"] == "greeting"
    assert [f.name for f in node["functions"]] == ["choose_intent"]
    assert node["role_message"].startswith("You are a warm")
    assert node["task_messages"][0] == {
        "role": "developer",
        "content": load(EXAMPLE)["nodes"][0]["task_messages"][0]["content"],
    }
    b2 = AgentBuilder.from_dict(load(EXAMPLE))
    assert b2.config == b.config
    assert b.global_functions() == []


def test_defaults_and_minimal_doc():
    cfg = AgentConfig.from_dict({"name": "Empty"})
    assert cfg.initial_node == "" and cfg.nodes == []
    assert cfg.voice_id == DEFAULT_VOICE_ID and cfg.model == DEFAULT_MODEL
    assert cfg.persona == ""


def test_unknown_keys_are_ignored_not_rejected():
    data = load(EXAMPLE)
    data["legacy_field"] = 1
    data["nodes"][0]["ui_position"] = {"x": 1, "y": 2}
    data["nodes"][0]["edges"][0]["id"] = "t1"
    cfg = AgentConfig.from_dict(data)
    assert "legacy_field" not in cfg.to_dict()


def test_task_message_extra_keys_pass_through():
    cfg = AgentConfig.from_dict(
        {"name": "x", "nodes": [{"name": "a", "task_messages": [{"role": "system", "content": "c", "extra": 1}]}]}
    )
    assert cfg.nodes[0].task_messages[0].model_dump() == {"role": "system", "content": "c", "extra": 1}


def test_shape_errors_still_raise():
    with pytest.raises(ValidationError):
        AgentConfig.from_dict({"nodes": []})  # name missing
    with pytest.raises(ValidationError):
        AgentConfig.from_dict({"name": "x", "nodes": [{"name": "a", "edges": [{"function": "f"}]}]})  # no target
    with pytest.raises(ValidationError):
        AgentConfig.from_dict({"name": "x", "inputs": [{"name": "has space", "label": "L"}]})


def test_round_trip():
    cfg = AgentConfig.from_dict(load(EXAMPLE))
    assert AgentConfig.from_dict(cfg.to_dict()) == cfg


def test_json_schema_export():
    schema = agent_json_schema()
    assert schema["title"] == "AgentConfig"
    assert schema["required"] == ["name"]
    props = schema["properties"]
    for key in ("name", "initial_node", "nodes", "persona", "voice_id", "model", "global_edges", "inputs"):
        assert key in props
    defs = schema["$defs"]
    assert {"Edge", "Node", "AgentInput", "TaskMessage"} <= set(defs)
    assert "tools" in defs["Node"]["properties"]
    assert defs["AgentInput"]["properties"]["required"]["default"] is True
    assert schema.get("additionalProperties") is not False
