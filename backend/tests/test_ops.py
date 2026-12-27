"""Edit ops: typed changes that compile to JSON Patch."""

import pytest

from agent_builder import AgentConfig, validate
from agent_builder.patch import apply_patch
from copilot.ops import OpError, compile_ops
from tests.helpers import BASELINES, load


@pytest.fixture
def clinic() -> AgentConfig:
    return AgentConfig.from_dict(load(BASELINES / "clinic_scheduler.json"))


def errors(config):
    return [p.message for p in validate(config) if p.severity == "error"]


def edge(config, name):
    return next(e for n in config.nodes for e in n.edges if e.function == name)


EVERY_GRAPH_OP = [
    {"op": "set_persona", "text": "Kind."},
    {"op": "set_instructions", "step": "greeting", "text": "Say hi."},
    {"op": "set_tools", "step": "find_slots", "tools": ["find_open_slots", "lookup_patient"]},
    {"op": "set_guard", "transition": "day_preferred", "text": "They named a day."},
    {"op": "set_fields", "transition": "day_preferred", "properties": {"day": {"type": "string"}}, "required": ["day"]},
    {"op": "set_requires", "transition": "slot_selected", "tools": ["book_appointment"]},
    {"op": "add_step", "name": "say_hours", "instructions": "Tell the hours.", "end": True},
    {"op": "add_transition", "step": "ask_intent", "name": "ask_hours", "guard": "Hours?", "target": "say_hours"},
    {"op": "add_transition", "step": None, "name": "wrong_number", "guard": "Wrong number.", "target": "say_hours"},
    {"op": "retarget_transition", "transition": "verification_failed", "target": "say_hours"},
    {
        "op": "insert_step",
        "transition": "cancel_reason_recorded",
        "step": {"name": "offer_new", "instructions": "Offer a new one."},
        "onward": {"name": "offer_done", "guard": "They answered."},
    },
    {"op": "set_start", "step": "verify_identity"},
]


def test_every_graph_op(clinic):
    edit = compile_ops(clinic, "graph", EVERY_GRAPH_OP)
    c = edit.config
    assert errors(c) == [] and len(edit.lines) == len(EVERY_GRAPH_OP) and all(edit.lines)
    assert c.persona == "Kind." and c.initial_node == "verify_identity"
    assert c.node("greeting").task_messages[0].content == "Say hi."
    assert c.node("find_slots").tools == ["find_open_slots", "lookup_patient"]
    assert edge(c, "day_preferred").required == ["day"] and edge(c, "day_preferred").description == "They named a day."
    assert edge(c, "slot_selected").requires == ["book_appointment"]
    assert edge(c, "ask_hours").target == edge(c, "verification_failed").target == "say_hours"
    assert c.global_edges[-1].function == "wrong_number"
    assert edge(c, "cancel_reason_recorded").target == "offer_new" and edge(c, "offer_done").target == "confirm"
    # The patch alone gives the same agent, and the input is untouched.
    assert AgentConfig.from_dict(apply_patch(clinic.to_dict(), edit.patch)).to_dict() == c.to_dict()
    assert clinic.persona != "Kind."


def test_stored_ops_name_everything_by_id_and_compile_to_the_same_agent(clinic):
    edit = compile_ops(clinic, "graph", EVERY_GRAPH_OP)
    assert compile_ops(clinic, "graph", edit.ops).config.to_dict() == edit.config.to_dict()
    # So they survive a rename that happened in between.
    renamed = clinic.to_dict()
    renamed["nodes"][0]["name"] = renamed["initial_node"] = "hello"
    assert compile_ops(AgentConfig.from_dict(renamed), "graph", edit.ops[:3]).config.node("hello") is not None


def test_a_transition_can_be_named_with_its_step(clinic):
    doc = clinic.to_dict()
    doc["nodes"][1]["edges"][1]["function"] = "slot_selected"  # now two steps have one
    two = AgentConfig.from_dict(doc)
    with pytest.raises(OpError, match="could be verify_identity.slot_selected, pick_slot.slot_selected"):
        compile_ops(two, "graph", [{"op": "set_guard", "transition": "slot_selected", "text": "x"}])
    edit = compile_ops(two, "graph", [{"op": "set_guard", "transition": "pick_slot.slot_selected", "text": "x"}])
    assert edit.ops[0]["transition"] == "tr_9d4d9f17"


@pytest.mark.parametrize(
    "op, message",
    [
        ({"op": "set_start", "step": "nope"}, "op 1: there is no step 'nope'. The steps are greeting,"),
        ({"op": "set_guard", "transition": "nope", "text": ""}, "there is no transition 'nope'"),
        ({"op": "add_step", "name": "confirm", "instructions": "x"}, "already exists"),
        ({"op": "add_step", "name": "two words", "instructions": "x"}, "name"),
        (
            {"op": "add_transition", "step": "pick_slot", "name": "book_appointment", "guard": "", "target": "confirm"},
            "already used",  # by the step's tool
        ),
        ({"op": "delete_step", "step": "confirm"}, "delete_step"),
        ({"op": "add_rule", "rule": {"type": "before"}}, "add_rule"),  # not in a graph change
        ({"op": "set_start"}, "step: Field required"),
        ({"op": "set_start", "step": "confirm", "extra": 1}, "extra"),
    ],
)
def test_bad_ops_say_what_is_wrong(clinic, op, message):
    with pytest.raises(OpError) as e:
        compile_ops(clinic, "graph", [op])
    assert message in str(e.value)


def change(config, *ops):
    return compile_ops(config, "change", list(ops))


def test_everything_else_in_the_file_can_be_changed_in_one_go(clinic):
    actions = {"before": [{"type": "tts_say", "text": "One moment."}], "after": []}
    ops = [
        {"op": "rename_step", "step": "greeting", "name": "hello"},
        {"op": "rename_step", "step": "confirm", "name": "wrap_up"},
        {"op": "set_step_persona", "step": "hello", "text": "Cheerful."},
        {"op": "set_step_actions", "step": "hello", **actions},
        {"op": "rename_transition", "transition": "day_preferred", "name": "day_named"},
        {"op": "remove_step", "step": "find_slots", "callers_go_to": "pick_slot"},
        {"op": "set_voice", "voice": "adam"},
        {"op": "set_model", "model": "gpt-6-luna"},
        {"op": "add_guideline", "text": "Be brief."},
        {"op": "remove_rule", "rule": "rule_retries"},
    ]
    edit = change(clinic, *ops)
    c = edit.config
    assert errors(c) == [] and len(edit.lines) == len(ops)
    assert c.initial_node == "hello" and c.node("confirm") is None and c.node("find_slots") is None
    targets = {e.target for n in c.nodes for e in n.edges} | {e.target for e in c.global_edges}
    assert "wrap_up" in targets and targets <= {n.name for n in c.nodes}
    assert c.node("hello").role_message == "Cheerful." and c.node("hello").pre_actions == actions["before"]
    assert (c.voice_id, c.model) == ("pNInz6obpgDQGcFmaJgB", "gpt-6-luna")
    assert "rule_retries" not in [r.id for r in c.rules] and c.guidelines[-1].text == "Be brief."
    # What is stored compiles to the same agent.
    assert change(clinic, *edit.ops).config.to_dict() == c.to_dict()
    back = change(c, {"op": "set_step_persona", "step": "hello", "text": None}).config
    assert back.node("hello").role_message is None


def test_a_removed_step_says_where_its_callers_go(clinic):
    gone = {"op": "remove_step", "step": "find_slots"}
    with pytest.raises(OpError, match="callers_go_to: Field required"):
        change(clinic, gone)
    with pytest.raises(OpError, match=r"still leads to find_slots: .*\. Say in `callers_go_to`"):
        change(clinic, {**gone, "callers_go_to": None})
    with pytest.raises(OpError, match="the start of the call"):
        change(clinic, {"op": "remove_step", "step": "greeting", "callers_go_to": None})
    with pytest.raises(OpError, match="can't go to find_slots"):
        change(clinic, {**gone, "callers_go_to": "find_slots"})
    start = change(clinic, {"op": "remove_step", "step": "greeting", "callers_go_to": "ask_intent"}).config
    assert start.initial_node == "ask_intent"
    # Nothing leads to a step any more: then nobody has to go anywhere.
    alone = change(clinic, {"op": "add_step", "name": "extra", "instructions": "x"}).config
    assert change(alone, {"op": "remove_step", "step": "extra", "callers_go_to": None}).config == clinic


def test_transitions_go_and_an_end_step_has_none(clinic):
    step = clinic.node("verify_identity")
    end = {"op": "set_step_end", "step": "verify_identity", "end": True}
    with pytest.raises(OpError, match=", ".join(e.function for e in step.edges)):
        change(clinic, end)
    c = change(clinic, *({"op": "remove_transition", "transition": e.id} for e in step.edges), end).config
    assert c.node("verify_identity").end and c.node("verify_identity").edges == []
    assert not change(c, {**end, "end": False}).config.node("verify_identity").end
    first = clinic.global_edges[0]
    assert first not in change(clinic, {"op": "remove_transition", "transition": first.id}).config.global_edges


@pytest.mark.parametrize(
    "op, message",
    [
        ({"op": "rename_step", "step": "greeting", "name": "confirm"}, "already exists"),
        ({"op": "rename_transition", "transition": "slot_selected", "name": "book_appointment"}, "already used"),
        ({"op": "set_voice", "voice": "Rachel"}, "The voices are Matilda, Adam, Sarah."),
        ({"op": "set_model", "model": "gpt-2"}, "The models are gpt-6.1-terra, gpt-6-luna."),
        ({"op": "set_input", "name": "x", "label": "X"}, "Only outgoing agents"),
        ({"op": "remove_input", "name": "x"}, "there is no input 'x'"),
    ],
)
def test_what_the_new_ops_refuse(clinic, op, message):
    with pytest.raises(OpError) as e:
        change(clinic, op)
    assert message in str(e.value)


def test_inputs_of_an_outgoing_agent():
    agent = AgentConfig.from_dict(load(BASELINES / "appointment_reminder.json"))
    used = next(i.name for i in agent.inputs if "{{" + i.name + "}}" in str(agent.to_dict()))
    with pytest.raises(OpError, match="is still used in"):
        change(agent, {"op": "remove_input", "name": used})
    ops = [{"op": "add_input", "name": "ward", "label": "Ward"}]
    more = change(agent, *ops, {"op": "set_input", "name": "ward", "label": "Unit", "description": "Where."}).config
    assert (more.inputs[-1].label, more.inputs[-1].description, more.inputs[-1].required) == ("Unit", "Where.", True)
    assert change(more, {"op": "remove_input", "name": "ward"}).config == agent


def test_building_an_agent_from_nothing():
    blank = AgentConfig(name="New")
    edit = compile_ops(
        blank,
        "graph",
        [
            {"op": "add_step", "name": "hello", "instructions": "Greet."},
            {"op": "add_step", "name": "bye", "instructions": "Bye.", "end": True},
            {"op": "add_transition", "step": "hello", "name": "done", "guard": "Finished.", "target": "bye"},
        ],
    )
    assert edit.config.initial_node == "hello" and errors(edit.config) == []


def test_changing_a_check_settles_whether_it_still_fits(clinic):
    line = next(g for g in clinic.guidelines if g.id == "gl_booked")
    line.meta["reworded_from"] = "Never promise a booking."
    rule = {**line.checks[0].model_dump(mode="json"), "text": "Booked first."}
    ops = (
        {"op": "set_rule", "rule": rule},
        {"op": "remove_rule", "rule": rule["id"]},
        {"op": "add_rule", "rule": {**rule, "id": ""}},
    )
    for op in ops:
        after = compile_ops(clinic, "rules", [op]).config
        assert next(g for g in after.guidelines if g.id == "gl_booked").meta == {}
    other = compile_ops(clinic, "rules", [{"op": "remove_rule", "rule": "rule_retries"}]).config
    assert next(g for g in other.guidelines if g.id == "gl_booked").meta == line.meta


def test_rules_and_guidelines(clinic):
    rule = {"type": "max_retries", "text": "One booking.", "guideline_id": "gl_booked", "max": 1}
    rule["a"] = [{"kind": "side_effect", "ref": "appointment_booked"}]
    edit = compile_ops(
        clinic, "rules", [{"op": "add_rule", "rule": rule}, {"op": "remove_rule", "rule": "rule_retries"}]
    )
    ids = [r.id for r in edit.config.rules]
    new = edit.ops[0]["rule"]["id"]
    line = next(g for g in edit.config.guidelines if g.id == "gl_booked")
    assert "rule_retries" not in ids and [r.id for r in line.checks] == ["rule_booked", new]
    changed = compile_ops(edit.config, "rules", [{"op": "set_rule", "rule": {**edit.ops[0]["rule"], "max": 2}}]).config
    assert next(r for r in changed.rules if r.id == new).max == 2
    elsewhere = {**edit.ops[0]["rule"], "guideline_id": "gl_move"}
    moved = compile_ops(edit.config, "rules", [{"op": "set_rule", "rule": elsewhere}]).config
    assert [[r.id for r in g.checks] for g in moved.guidelines if g.id in ("gl_booked", "gl_move")] == [
        ["rule_booked"],
        [new],
    ]
    for source in (None, "gl_nope"):
        with pytest.raises(OpError, match="guideline"):
            compile_ops(clinic, "rules", [{"op": "add_rule", "rule": {**rule, "guideline_id": source}}])
    edit = compile_ops(
        clinic,
        "guidelines",
        [
            {"op": "add_guideline", "text": "Be brief."},
            {"op": "set_guideline", "guideline": "gl_move", "text": "Moves cancel the old one."},
            {"op": "remove_guideline", "guideline": "gl_advice"},
            {"op": "remove_guideline", "guideline": "gl_booked"},
        ],
    )
    assert edit.lines[3].endswith(", and its 1 check") and "rule_booked" not in [r.id for r in edit.config.rules]
    lines = {g.id: g.text for g in edit.config.guidelines}
    assert (
        "gl_advice" not in lines and lines["gl_move"] == "Moves cancel the old one." and "Be brief." in lines.values()
    )
