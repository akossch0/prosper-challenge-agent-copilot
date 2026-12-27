import pytest

from agent_builder import AgentBuilder, AgentConfig, MissingInputError, find_placeholders
from agent_builder.inputs import NOT_PROVIDED, apply_inputs, substitute
from tests.helpers import minimal


def doc_with_inputs():
    doc = minimal(persona="Calling about claim {{claim_number}} for {{patient_name}}.")
    doc["nodes"][0]["role_message"] = "Override for {{patient_name}}"
    doc["nodes"][1]["task_messages"][0]["content"] = "Mention {{ note }} and {{claim_number}}."
    doc["inputs"] = [
        {"name": "claim_number", "label": "Claim"},
        {"name": "patient_name", "label": "Patient"},
        {"name": "note", "label": "Note", "required": False},
    ]
    return doc


def test_find_placeholders():
    assert find_placeholders("a {{x}} b {{ y }} {{x}} {{bad name}} {x}") == ["x", "y"]
    assert find_placeholders(None) == []


def test_substitute_leaves_unknown():
    assert substitute("{{a}} {{b}}", {"a": "1"}) == "1 {{b}}"


def test_apply_inputs_everywhere():
    cfg = AgentConfig.from_dict(doc_with_inputs())
    r = apply_inputs(cfg, {"claim_number": "NF-1", "patient_name": "Dana", "unused": "x"})
    assert r.persona == "Calling about claim NF-1 for Dana."
    assert r.nodes[0].role_message == "Override for Dana"
    assert r.nodes[1].task_messages[0].content == f"Mention {NOT_PROVIDED} and NF-1."
    # Original untouched.
    assert "{{claim_number}}" in cfg.persona


def test_missing_required_input_raises_clear_error():
    cfg = AgentConfig.from_dict(doc_with_inputs())
    with pytest.raises(MissingInputError) as exc:
        AgentBuilder(cfg, inputs={"claim_number": "  "})
    assert exc.value.missing == ["claim_number", "patient_name"]
    assert "claim_number" in str(exc.value) and "patient_name" in str(exc.value)


def test_builder_substitutes_before_compiling(fm):
    b = AgentBuilder.from_dict(doc_with_inputs(), inputs={"claim_number": "NF-1", "patient_name": "Dana", "note": "hi"})
    first = b.build_initial_node()
    assert first["role_message"] == "Override for Dana"
    second = b.build_node("b")
    assert second["role_message"] == "Calling about claim NF-1 for Dana."
    assert second["task_messages"][0]["content"] == "Mention hi and NF-1."
    # The authored config keeps its placeholders.
    assert "{{claim_number}}" in b.config.persona
