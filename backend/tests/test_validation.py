import copy

import pytest

from agent_builder import AgentBuilder, AgentConfig, AgentValidationError, validate
from agent_builder.validation import ERROR_CODES, WARNING_CODES
from tests.helpers import minimal


def problems_of(doc):
    return validate(AgentConfig.from_dict(doc))


def codes(doc, severity=None):
    return [p.code for p in problems_of(doc) if severity is None or p.severity == severity]


def test_minimal_is_clean():
    assert problems_of(minimal()) == []


# ---- errors -------------------------------------------------------------------


def test_no_steps():
    probs = problems_of({"name": "x", "initial_node": "", "nodes": []})
    assert [p.code for p in probs] == ["no_steps"]
    assert probs[0].severity == "error"


@pytest.mark.parametrize("start", ["", "nope"])
def test_missing_start(start):
    assert "missing_start" in codes(minimal(initial_node=start), "error")


def test_duplicate_step():
    doc = minimal()
    doc["nodes"].append(copy.deepcopy(doc["nodes"][1]))
    probs = [p for p in problems_of(doc) if p.code == "duplicate_step"]
    assert len(probs) == 1 and probs[0].step == "b" and probs[0].severity == "error"


def test_duplicate_id():
    doc = minimal()
    doc["nodes"][0]["id"] = "step_same"
    doc["nodes"][1]["id"] = "step_same"
    probs = [p for p in problems_of(doc) if p.code == "duplicate_id"]
    assert len(probs) == 1 and probs[0].severity == "error" and probs[0].step == "a"
    # A step and a transition may not share one either: ids are unique in the agent.
    doc = minimal()
    doc["nodes"][0]["id"] = "x1"
    doc["nodes"][0]["edges"][0]["id"] = "x1"
    assert "duplicate_id" in codes(doc, "error")


def test_unknown_target_step_and_global():
    doc = minimal()
    doc["nodes"][0]["edges"][0]["target"] = "ghost"
    doc["global_edges"] = [{"function": "g", "description": "", "target": "ghost2"}]
    probs = [p for p in problems_of(doc) if p.code == "unknown_target"]
    assert {(p.step, p.transition) for p in probs} == {("a", "go_b"), (None, "g")}


def test_unknown_tool():
    doc = minimal()
    doc["nodes"][0]["tools"] = ["lookup_patient", "teleport"]
    probs = [p for p in problems_of(doc) if p.code == "unknown_tool"]
    assert len(probs) == 1 and "teleport" in probs[0].message and probs[0].step == "a"


@pytest.mark.parametrize("bad", ["has space", "", "x" * 65, "dot.name", "émoji"])
def test_invalid_function_name(bad):
    doc = minimal()
    doc["nodes"][0]["edges"][0]["function"] = bad
    assert "invalid_function_name" in codes(doc, "error")


def test_invalid_global_function_name():
    doc = minimal(global_edges=[{"function": "bad name", "description": "", "target": "b"}])
    probs = [p for p in problems_of(doc) if p.code == "invalid_function_name"]
    assert len(probs) == 1 and probs[0].step is None


def test_valid_function_name_edge_cases():
    doc = minimal()
    doc["nodes"][0]["edges"][0]["function"] = "a-B_9" + "x" * 59  # 64 chars
    assert "invalid_function_name" not in codes(doc)


def test_required_not_in_properties():
    doc = minimal()
    doc["nodes"][0]["edges"][0]["required"] = ["x", "y"]
    probs = [p for p in problems_of(doc) if p.code == "required_not_in_properties"]
    assert len(probs) == 1 and "'y'" in probs[0].message


def test_duplicate_name_step_transition_vs_tool():
    doc = minimal()
    doc["nodes"][0]["tools"] = ["lookup_patient"]
    doc["nodes"][0]["edges"][0]["function"] = "lookup_patient"
    probs = [p for p in problems_of(doc) if p.code == "duplicate_name"]
    assert len(probs) == 1 and probs[0].severity == "error" and probs[0].step == "a"


def test_duplicate_name_global_vs_tool():
    doc = minimal(global_edges=[{"function": "lookup_patient", "description": "", "target": "b"}])
    doc["nodes"][0]["tools"] = ["lookup_patient"]
    probs = [p for p in problems_of(doc) if p.code == "duplicate_name"]
    assert len(probs) == 1 and probs[0].step == "a" and probs[0].severity == "error"


def test_transition_named_like_tool_in_other_step_is_fine():
    doc = minimal()
    doc["nodes"][0]["edges"][0]["function"] = "cancel_appointment"
    doc["nodes"][1]["tools"] = ["cancel_appointment"]
    assert "duplicate_name" not in codes(doc)


def test_undeclared_input_everywhere():
    doc = minimal(persona="Hi {{who}}")
    doc["nodes"][0]["role_message"] = "Role {{role_x}}"
    doc["nodes"][1]["task_messages"][0]["content"] = "Bye {{ claim_number }} {{who}}"
    probs = [p for p in problems_of(doc) if p.code == "undeclared_input"]
    assert {(p.step, p.message.split("'")[1]) for p in probs} == {
        (None, "{{who}}"),
        ("a", "{{role_x}}"),
        ("b", "{{claim_number}}"),
        ("b", "{{who}}"),
    }
    doc["inputs"] = [{"name": n, "label": n} for n in ("who", "role_x", "claim_number")]
    assert "undeclared_input" not in codes(doc)


# ---- warnings -------------------------------------------------------------------


def test_duplicate_name_within_step():
    doc = minimal()
    doc["nodes"][0]["edges"].append(copy.deepcopy(doc["nodes"][0]["edges"][0]))
    probs = [p for p in problems_of(doc) if p.code == "duplicate_name"]
    assert len(probs) == 1 and probs[0].severity == "error" and probs[0].step == "a"


def test_duplicate_name_step_vs_global():
    doc = minimal(global_edges=[{"function": "go_b", "description": "", "target": "b"}])
    probs = [p for p in problems_of(doc) if p.code == "duplicate_name"]
    assert len(probs) == 1 and probs[0].step == "a" and probs[0].transition == "go_b"


def test_duplicate_global_names():
    g = {"function": "g", "description": "", "target": "b"}
    probs = [p for p in problems_of(minimal(global_edges=[g, dict(g)])) if p.code == "duplicate_name"]
    assert len(probs) == 1 and probs[0].step is None and probs[0].severity == "error"


def test_unreachable_step():
    doc = minimal()
    doc["nodes"].append({"name": "island", "task_messages": [], "end": True})
    probs = [p for p in problems_of(doc) if p.code == "unreachable_step"]
    assert [p.step for p in probs] == ["island"] and probs[0].severity == "warning"


def test_global_edge_makes_step_reachable():
    doc = minimal(global_edges=[{"function": "g", "description": "", "target": "island"}])
    doc["nodes"].append({"name": "island", "task_messages": [], "end": True})
    assert "unreachable_step" not in codes(doc)


def test_incoming_with_inputs():
    inputs = [{"name": "patient_name", "label": "Patient name"}]
    probs = [p for p in problems_of(minimal(inputs=inputs)) if p.code == "incoming_with_inputs"]
    assert len(probs) == 1 and probs[0].severity == "warning"
    assert "incoming_with_inputs" not in codes(minimal(inputs=inputs, direction="outgoing"))


def test_dead_end():
    doc = minimal()
    doc["nodes"][1]["end"] = False
    probs = [p for p in problems_of(doc) if p.code == "dead_end"]
    assert [p.step for p in probs] == ["b"]
    # A global transition alone is not a way forward.
    doc["global_edges"] = [{"function": "g", "description": "", "target": "a"}]
    probs = [p for p in problems_of(doc) if p.code == "dead_end"]
    assert [p.step for p in probs] == ["b"] and "only the global transitions" in probs[0].message
    # A step transition is.
    doc["nodes"][1]["edges"] = [{"function": "back", "description": "", "target": "a"}]
    assert "dead_end" not in codes(doc)


def _graph(edges, ends=(), **extra):
    """An agent from {step: "targets"}; the first step is the start."""
    nodes = [
        {
            "name": name,
            "task_messages": [],
            "end": name in ends,
            "edges": [{"function": f"to_{t}", "description": "", "target": t} for t in targets],
        }
        for name, targets in edges.items()
    ]
    return {"name": "x", "initial_node": next(iter(edges)), "nodes": nodes, **extra}


def _stuck(doc):
    probs = [p for p in problems_of(doc) if p.code == "no_way_to_end"]
    assert all(p.severity == "warning" for p in probs)
    return [p.step for p in probs]


def test_loop_without_a_way_to_an_end():
    # a can still end, b and c only lead to each other.
    assert _stuck(_graph({"a": "be", "b": "c", "c": "b", "e": ""}, ends="e")) == ["b", "c"]
    # The step before the loop is stuck too when the loop is its only way on.
    assert _stuck(_graph({"a": "b", "b": "b", "e": ""}, ends="e")) == ["a", "b"]
    # No end step anywhere.
    assert _stuck(_graph({"a": "b", "b": "a"})) == ["a", "b"]


def test_loop_with_a_way_out_is_fine():
    assert _stuck(_graph({"a": "ab", "b": "ae", "e": ""}, ends="e")) == []


def test_loop_is_reported_once_and_only_as_a_loop():
    # A dead end is the problem, not the steps before it; the same for a transition to a step that is gone.
    assert _stuck(_graph({"a": "b", "b": "ac", "c": ""})) == []
    assert _stuck(_graph({"a": "b", "b": "x"})) == []
    # An unreachable loop is unreachable, nothing more.
    assert codes(_graph({"a": "e", "e": "", "b": "c", "c": "b"}, ends="e")) == ["unreachable_step"] * 2


def test_a_global_transition_is_not_a_way_out_of_a_loop():
    doc = _graph({"a": "b", "b": "a", "e": ""}, ends="e")
    doc["global_edges"] = [{"function": "g", "description": "", "target": "e"}]
    assert _stuck(doc) == ["a", "b"]
    assert "apart from the global transitions" in next(p.message for p in problems_of(doc) if p.step == "a")


def test_end_step_has_transitions():
    doc = minimal()
    doc["nodes"][1]["edges"] = [{"function": "back", "description": "", "target": "a"}]
    probs = [p for p in problems_of(doc) if p.code == "end_step_has_transitions"]
    assert [p.step for p in probs] == ["b"]


def test_warnings_do_not_block_compile_and_errors_do():
    doc = minimal()
    doc["nodes"].append({"name": "island", "task_messages": [], "end": True})
    AgentBuilder.from_dict(doc)  # warning only
    doc["nodes"][0]["edges"][0]["target"] = "ghost"
    with pytest.raises(AgentValidationError) as exc:
        AgentBuilder.from_dict(doc)
    assert any(p.code == "unknown_target" for p in exc.value.problems)
    assert "unknown_target" in str(exc.value)


def test_errors_sorted_before_warnings():
    doc = minimal()
    doc["nodes"].append({"name": "island", "task_messages": [], "end": True})
    doc["nodes"][0]["tools"] = ["teleport"]
    sev = [p.severity for p in problems_of(doc)]
    assert sev == sorted(sev, key=lambda s: s != "error")


def test_every_code_is_covered_here_or_in_test_rules():
    import pathlib

    src = "".join(pathlib.Path(__file__).with_name(f).read_text() for f in ("test_validation.py", "test_rules.py"))
    for code in ERROR_CODES + WARNING_CODES:
        assert f'"{code}"' in src, code


def test_unknown_or_malformed_actions_are_errors():
    from agent_builder import AgentConfig, validate
    from tests.helpers import minimal

    doc = minimal()
    doc["nodes"][1]["post_actions"] = [{"type": "hang_up"}]
    doc["nodes"][0]["pre_actions"] = [{"type": "tts_say"}, {"type": "tts_say", "text": "One moment."}]
    problems = validate(AgentConfig.from_dict(doc))
    bad = [(p.code, p.step) for p in problems if p.severity == "error"]
    assert bad == [("invalid_action", "a"), ("invalid_action", "b")]


def test_valid_actions_pass():
    from agent_builder import AgentConfig, validate
    from tests.helpers import minimal

    doc = minimal()
    doc["nodes"][1]["post_actions"] = [
        {"type": "tts_say", "text": "Bye."},
        {"type": "end_conversation", "text": "Bye."},
    ]
    assert not [p for p in validate(AgentConfig.from_dict(doc)) if p.severity == "error"]


def test_pipecat_reserved_function_name_is_an_error():
    from agent_builder import AgentConfig, validate
    from tests.helpers import minimal

    doc = minimal()
    doc["nodes"][0]["edges"][0]["function"] = "cancel_async_tool_call"
    codes = [p.code for p in validate(AgentConfig.from_dict(doc)) if p.severity == "error"]
    assert codes == ["reserved_name"]


@pytest.mark.parametrize(
    "schema",
    [
        "string",
        {"type": "strin"},
        {"type": ["string", "nope"]},
        {"type": "array", "items": "string"},
        {"type": None},
        {"type": "array", "items": {"type": "strng"}},
    ],
)
def test_malformed_field_schema_is_an_error(schema):
    doc = minimal()
    doc["nodes"][0]["edges"][0]["properties"] = {"x": schema}
    probs = [p for p in problems_of(doc) if p.severity == "error"]
    assert [p.code for p in probs] == ["invalid_field_schema"]
    assert probs[0].transition == "go_b"
    with pytest.raises(AgentValidationError):
        AgentBuilder(AgentConfig.from_dict(doc))


def test_field_schema_without_type_or_with_nullable_type_passes():
    doc = minimal()
    doc["nodes"][0]["edges"][0]["properties"] = {
        "x": {"type": ["string", "null"]},
        "y": {"enum": ["a", "b"]},
    }
    assert not [p for p in problems_of(doc) if p.severity == "error"]


def test_unknown_task_message_role_is_an_error():
    doc = minimal()
    doc["nodes"][1]["task_messages"][0]["role"] = "narrator"
    probs = [p for p in problems_of(doc) if p.severity == "error"]
    assert [(p.code, p.step) for p in probs] == [("invalid_role", "b")]


@pytest.mark.parametrize(
    "requires, code",
    [(["lookup_patient"], None), (["nope"], "requires_unknown_tool"), (["lookup_claim"], "requires_missing_tool")],
)
def test_a_transition_waits_only_for_tools_its_step_has(requires, code):
    doc = minimal()
    doc["nodes"][0]["tools"] = ["lookup_patient"]
    doc["nodes"][0]["edges"][0]["requires"] = requires
    found = [p for p in problems_of(doc) if p.code.startswith("requires")]
    assert [(p.code, p.severity, p.step, p.transition) for p in found] == (
        [(code, "error", "a", "go_b")] if code else []
    )


def test_a_global_transition_cannot_wait_for_a_tool():
    doc = minimal(global_edges=[{"function": "help", "target": "b", "requires": ["lookup_patient"]}])
    assert ("requires_on_global", "help") in [(p.code, p.transition) for p in problems_of(doc)]
