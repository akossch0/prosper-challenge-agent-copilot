import pytest

from agent_builder import AgentBuilder, AgentValidationError, BuilderHooks, compile_agent
from mocks.dataset import new_dataset
from tests.helpers import BASELINE_FILES, TODAY, FakeFlowManager, RecordingHooks, minimal, user_actions


def by_name(functions):
    return {f.name: f for f in functions}


def with_globals(**extra):
    doc = minimal(
        global_edges=[
            {
                "function": "to_human",
                "description": "Caller wants a human.",
                "target": "b",
                "properties": {"reason": {"type": "string"}},
                "required": ["reason"],
            },
            {"function": "emergency", "description": "Emergency.", "target": "b"},
        ]
    )
    doc.update(extra)
    return doc


async def test_step_transition(hooks):
    b = AgentBuilder.from_dict(minimal(), hooks=hooks)
    node = b.build_initial_node()
    fn = by_name(node["functions"])["go_b"]
    assert fn.properties == {"x": {"type": "string"}} and fn.required == ["x"]
    fm = FakeFlowManager(current_node="a")
    result, next_node = await fn.handler({"x": "1"}, fm)
    assert result == {"status": "success", "x": "1"}
    assert next_node["name"] == "b"
    assert next_node["post_actions"] == [{"type": "end_conversation"}]
    # Nothing is recorded until Flows sets the node.
    assert fm.state == {} and hooks.events == []
    await fm.set_node(next_node)
    assert fm.state == {"x": "1"}
    assert hooks.events == [("transition", "a", "b", "go_b", {"x": "1"}, False), ("step", "b")]


async def test_transition_flows_drops_records_nothing(hooks):
    """Two transition calls in one LLM response: Flows sets only the last pending node."""
    compiled = compile_agent(with_globals(), hooks=hooks)
    fm = FakeFlowManager(current_node="a")
    step_fn = by_name(compiled.initial_node["functions"])["go_b"]
    _, dropped = await step_fn.handler({"x": "1"}, fm)
    _, kept = await compiled.global_functions[1].handler({}, fm)
    assert hooks.events == [] and fm.state == {}
    await fm.set_node(kept)
    assert hooks.events == [("transition", "a", "b", "emergency", {}, True), ("step", "b")]
    assert fm.state == {}  # the dropped transition's x was never collected


async def test_globals_compile_to_flowmanager_global_functions(hooks):
    compiled = compile_agent(with_globals(), hooks=hooks)
    names = [f.name for f in compiled.global_functions]
    assert names == ["to_human", "emergency"]
    # Not repeated in the step's own functions (FlowManager adds them to every node).
    assert [f.name for f in compiled.initial_node["functions"]] == ["go_b"]
    fm = FakeFlowManager(current_node="a")
    result, next_node = await compiled.global_functions[0].handler({"reason": "billing"}, fm)
    assert next_node["name"] == "b"
    await fm.set_node(next_node)
    assert result["reason"] == "billing" and fm.state["reason"] == "billing"
    assert hooks.events[0] == ("transition", "a", "b", "to_human", {"reason": "billing"}, True)
    assert hooks.events[1] == ("step", "b")


async def test_global_uses_current_step_as_from(hooks):
    doc = with_globals()
    doc["nodes"].append({"name": "c", "task_messages": [{"role": "developer", "content": "Wait."}]})
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager(current_node="c")
    _, nxt = await compiled.global_functions[1].handler({}, fm)
    await fm.set_node(nxt)
    assert hooks.events[0][1] == "c"


async def test_end_step_offers_no_transitions_and_ignores_globals(hooks):
    doc = with_globals()
    doc["nodes"][1]["edges"] = [{"function": "back", "description": "Back.", "target": "a"}]
    doc["nodes"][1]["tools"] = ["find_open_slots"]
    b = AgentBuilder.from_dict(doc, hooks=hooks)
    end_node = b.build_node("b")
    assert [f.name for f in end_node["functions"]] == ["find_open_slots"]
    # A global (or a stale handler) called while on the end step does not leave it.
    fm = FakeFlowManager(current_node="b")
    result, nxt = await b.global_functions()[1].handler({}, fm)
    assert nxt is None and result["status"] == "ignored"
    stale = by_name(b.build_node("a")["functions"])["go_b"]
    result, nxt = await stale.handler({"x": "1"}, fm)
    assert nxt is None and result["status"] == "ignored"
    assert hooks.events == []


async def test_consecutive_steps_sharing_a_transition_name_use_the_current_step(hooks):
    """A -> B -> C, both transitions named advance. Pipecat can keep A's handler registered
    for 'advance' while B advertises it; calling it on B must still go to C."""
    doc = {
        "name": "Chain",
        "initial_node": "a",
        "nodes": [
            {"name": "a", "edges": [{"function": "advance", "description": "Next.", "target": "b"}]},
            {
                "name": "b",
                "edges": [{"function": "advance", "description": "Next.", "target": "c"}],
                "tools": ["find_open_slots"],
            },
            {"name": "c", "end": True},
        ],
    }
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    fm.caller_says()
    a_advance = by_name(compiled.initial_node["functions"])["advance"]
    _, nxt = await a_advance.handler({}, fm)
    await fm.set_node(nxt)
    assert fm.current_node == "b"
    fm.caller_says()
    _, nxt = await a_advance.handler({}, fm)  # A's handler, called on B
    await fm.set_node(nxt)
    assert [e[1] for e in hooks.events if e[0] == "step"] == ["a", "b", "c"]
    transitions = [(e[1], e[2]) for e in hooks.events if e[0] == "transition"]
    assert transitions == [("a", "b"), ("b", "c")]


async def test_tool_events_carry_the_current_step(hooks):
    doc = minimal()
    doc["nodes"][0]["tools"] = ["find_open_slots"]
    doc["nodes"].insert(
        1,
        {
            "name": "pick",
            "tools": ["find_open_slots"],
            "edges": [{"function": "done", "description": "", "target": "b"}],
        },
    )
    doc["nodes"][0]["edges"][0]["target"] = "pick"
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager(current_node="pick")
    tool = by_name(compiled.initial_node["functions"])["find_open_slots"]  # built for step a
    await tool.handler({}, fm)
    assert {e[1] for e in hooks.events if e[0] in ("tool_call", "tool_result")} == {"pick"}


async def test_name_clash_is_rejected():
    doc = with_globals()
    doc["nodes"][0]["edges"].append({"function": "emergency", "description": "Own.", "target": "a"})
    with pytest.raises(AgentValidationError) as e:
        AgentBuilder.from_dict(doc)
    assert [p.code for p in e.value.problems if p.severity == "error"] == ["duplicate_name"]


async def test_every_global_is_a_flowmanager_global():
    b = AgentBuilder.from_dict(with_globals())
    assert [f.name for f in b.global_functions()] == [g["function"] for g in with_globals()["global_edges"]]


async def test_transition_event_carries_transition_id(hooks):
    b = AgentBuilder.from_dict(minimal(), hooks=hooks)
    edge = b.resolved.nodes[0].edges[0]
    seen = {}

    async def capture(**kw):
        seen.update(kw)

    hooks.on_transition = capture
    fm = FakeFlowManager("a")
    _, nxt = await by_name(b.build_initial_node()["functions"])["go_b"].handler({}, fm)
    await fm.set_node(nxt)
    assert seen["transition_id"] == edge.id and edge.id


async def test_tool_stays_on_step(hooks):
    doc = minimal()
    doc["nodes"][0]["tools"] = ["lookup_patient"]
    b = AgentBuilder.from_dict(doc, hooks=hooks, dataset=new_dataset(TODAY))
    funcs = by_name(b.build_initial_node()["functions"])
    assert set(funcs) == {"go_b", "lookup_patient"}
    tool = funcs["lookup_patient"]
    assert tool.required == ["full_name", "date_of_birth"]
    fm = FakeFlowManager("a")
    result, next_node = await tool.handler({"full_name": "dana  REYES", "date_of_birth": "1988-04-12"}, fm)
    assert next_node is None
    assert result["found"] is True and result["patient"]["patient_id"] == "pat-1001"
    assert fm.state == {}  # tools do not write collected fields
    assert [e[0] for e in hooks.events] == ["tool_call", "tool_result"]
    assert hooks.events[0] == (
        "tool_call",
        "a",
        "lookup_patient",
        {"full_name": "dana  REYES", "date_of_birth": "1988-04-12"},
    )
    assert hooks.events[1][3]["found"] is True


async def test_tools_mutate_only_the_builders_dataset():
    doc = minimal()
    doc["nodes"][0]["tools"] = ["cancel_appointment"]
    b1 = AgentBuilder.from_dict(doc)
    b2 = AgentBuilder.from_dict(doc)
    fn = by_name(b1.build_initial_node()["functions"])["cancel_appointment"]
    result, _ = await fn.handler({"appointment_id": "appt-5001"}, FakeFlowManager("a"))
    assert result["cancelled"] is True

    def status(ds):
        return next(a for a in ds["appointments"] if a["appointment_id"] == "appt-5001")["status"]

    assert status(b1.dataset) == "cancelled"
    assert status(b2.dataset) == "scheduled"


async def test_compiled_initialize_emits_step_then_initializes(hooks):
    compiled = compile_agent(minimal(), hooks=hooks)
    calls = []

    class FM(FakeFlowManager):
        async def initialize(self, node):
            calls.append(node["name"])
            await self.set_node(node)

    await compiled.initialize(FM())
    assert hooks.events == [("step", "a")] and calls == ["a"]
    assert compiled.initial_step == "a"


async def test_default_hooks_are_noops():
    compiled = compile_agent(minimal())
    assert isinstance(compiled.hooks, BuilderHooks)
    _, nxt = await compiled.initial_node["functions"][0].handler({"x": "1"}, FakeFlowManager("a"))
    assert nxt["name"] == "b"


def test_role_message_override_and_actions_pass_through():
    doc = minimal()
    doc["nodes"][0]["role_message"] = "Special."
    doc["nodes"][0]["pre_actions"] = [{"type": "tts_say", "text": "One moment."}]
    doc["nodes"][1]["post_actions"] = [{"type": "tts_say", "text": "Bye."}]
    b = AgentBuilder.from_dict(doc)
    a = b.build_node("a")
    assert a["role_message"] == "Special." and user_actions(a["pre_actions"]) == [
        {"type": "tts_say", "text": "One moment."}
    ]
    assert "post_actions" not in a
    # Explicit post_actions run first; an end step still ends the call.
    assert b.build_node("b")["post_actions"] == [{"type": "tts_say", "text": "Bye."}, {"type": "end_conversation"}]
    assert b.build_node("b")["role_message"] == "You are a test agent."


def test_end_step_always_ends_the_call():
    doc = minimal()
    doc["nodes"][1]["post_actions"] = [
        {"type": "end_conversation", "text": "Bye."},
        {"type": "tts_say", "text": "Never."},
    ]
    b = AgentBuilder.from_dict(doc)
    assert b.build_node("b")["post_actions"] == [{"type": "end_conversation", "text": "Bye."}]


def test_empty_persona_with_a_step_override_does_not_leak():
    doc = minimal(persona="")
    doc["nodes"][0]["role_message"] = "Special."
    b = AgentBuilder.from_dict(doc)
    assert b.build_node("a")["role_message"] == "Special."
    role_b = b.build_node("b")["role_message"]
    assert role_b and role_b != "Special."


def test_empty_persona_without_overrides_stays_empty():
    b = AgentBuilder.from_dict(minimal(persona=""))
    assert not b.build_node("b")["role_message"]


@pytest.mark.parametrize("path", BASELINE_FILES, ids=lambda p: p.stem)
async def test_first_turn_guard_on_every_baseline(path):
    """No transition of the start step, and no global, goes through before the other person
    has said anything; tools are unaffected."""
    import json

    from mocks.dataset import list_records

    doc = json.loads(path.read_text())
    names = {i["name"] for i in doc.get("inputs", [])}
    record = next((r for r in list_records() if names <= set(r["fields"])), None)
    inputs = {k: v for k, v in (record["fields"] if record and names else {}).items() if k in names}
    hooks = RecordingHooks()
    b = AgentBuilder.from_dict(doc, inputs=inputs, hooks=hooks)
    start = doc["initial_node"]
    silent = FakeFlowManager(start, messages=[{"role": "developer", "content": "You speak first."}])
    fns = [
        f
        for f in b.build_initial_node()["functions"]
        if f.name not in {t for n in doc["nodes"] for t in n.get("tools", [])}
    ]
    fns += b.global_functions()
    assert fns
    for f in fns:
        required = {k: "x" for k in f.required}
        result, nxt = await f.handler(required, silent)
        assert nxt is None and result["status"] == "refused", f.name
    assert hooks.events == []


async def test_wider_guard_needs_new_words_since_the_step_began(hooks):
    """After a transition, the next step cannot be left until the other person speaks again;
    a global is held to the same rule, and a tool is not."""
    doc = minimal(global_edges=[{"function": "emergency", "description": "Emergency.", "target": "b"}])
    doc["nodes"][0]["tools"] = ["find_open_slots"]
    doc["nodes"].insert(
        1,
        {
            "name": "mid",
            "edges": [{"function": "go_b2", "description": "", "target": "b"}],
            "tools": ["find_open_slots"],
        },
    )
    doc["nodes"][0]["edges"][0]["target"] = "mid"
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager()  # the other person has said one thing
    await compiled.initialize(fm)
    funcs = by_name(compiled.initial_node["functions"])
    assert (await funcs["go_b"].handler({}, fm))[0]["status"] == "refused"  # nothing new since a began
    fm.caller_says("Book please.")
    _, nxt = await funcs["go_b"].handler({}, fm)
    await fm.set_node(nxt)
    mid = by_name(nxt["functions"])
    result, stay = await mid["go_b2"].handler({}, fm)
    assert stay is None and result["status"] == "refused" and "Ask first" in result["reason"]
    result, stay = await compiled.global_functions[0].handler({}, fm)
    assert stay is None and result["status"] == "refused"
    tool_result, stay = await mid["find_open_slots"].handler({}, fm)
    assert stay is None and "slots" in tool_result  # tools are not held back
    fm.caller_says("Thursday.")
    result, nxt = await mid["go_b2"].handler({}, fm)
    assert result["status"] == "success" and nxt["name"] == "b"


async def test_global_transition_cannot_fire_on_an_end_step(hooks):
    """On an end step a global is ignored, even after the other person speaks there (the wider
    guard would let a transition through), so the call ends where it is."""
    doc = minimal(global_edges=[{"function": "emergency", "description": "Emergency.", "target": "a"}])
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    fm.caller_says("Go on.")
    _, nxt = await by_name(compiled.initial_node["functions"])["go_b"].handler({}, fm)
    await fm.set_node(nxt)
    assert fm.current_node == "b"  # the end step
    before = list(hooks.events)
    for said in (None, "Wait, it's an emergency!"):
        if said:
            fm.caller_says(said)
        result, stay = await compiled.global_functions[0].handler({}, fm)
        assert stay is None and result["status"] == "ignored"
    assert hooks.events == before and fm.current_node == "b"


async def test_a_retry_self_loop_keeps_the_callers_answer_for_the_wider_guard(hooks):
    """Retry re-enters the same step; the caller's answer that led to it still counts, so the
    next transition out of the step needs no new words (it would otherwise ask a third time)."""
    doc = minimal()
    doc["nodes"][0]["edges"].append({"function": "retry", "description": "Again.", "target": "a"})
    compiled = compile_agent(doc, hooks=hooks)
    fm = FakeFlowManager()
    await compiled.initialize(fm)
    fm.caller_says("Dana Reyes, April 12th 1998.")
    funcs = by_name(compiled.initial_node["functions"])
    _, nxt = await funcs["retry"].handler({}, fm)
    await fm.set_node(nxt)
    result, nxt = await by_name(nxt["functions"])["go_b"].handler({}, fm)
    assert result["status"] == "success" and nxt["name"] == "b"
