import json
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
BASELINES = BACKEND / "baselines"
BASELINE_FILES = sorted(BASELINES.glob("*.json"))

# A fixed day (a Tuesday) so dataset dates are deterministic in tests.
TODAY = date(2026, 12, 15)


class FakeFlowManager:
    """Just enough of FlowManager for calling FlowsFunctionSchema handlers directly."""

    def __init__(self, current_node=None, messages=None):
        self.state: dict = {}
        self.current_node = current_node
        # The LLM context. By default the other person has spoken (the first-turn guard passes).
        self.messages = [{"role": "user", "content": "Hello?"}] if messages is None else messages

    def get_current_context(self):
        return self.messages

    def caller_says(self, text="Yes."):
        """The other person speaks (a new user message), as between steps in a real call."""
        self.messages.append({"role": "user", "content": text})

    async def set_node(self, node):
        """What Flows does when it sets a node: run its enter pre-action (records the step)."""
        for action in node.get("pre_actions", []):
            if action.get("type") == "prosper_enter_step":
                await action["handler"](action, self)
        self.current_node = node["name"]

    async def initialize(self, node):
        await self.set_node(node)


class RecordingHooks:
    def __init__(self):
        self.events: list[tuple] = []
        self.refusals: list[tuple] = []  # (step, function, code, missing)

    async def on_step(self, step):
        self.events.append(("step", step))

    async def on_transition(self, *, from_step, to_step, function, fields, is_global, transition_id=None):
        self.events.append(("transition", from_step, to_step, function, fields, is_global))

    async def on_transition_refused(self, *, step, function, transition_id, code, missing):
        self.refusals.append((step, function, code, missing))

    async def on_tool_call(self, *, step, tool, args):
        self.events.append(("tool_call", step, tool, args))

    async def on_tool_result(self, *, step, tool, result):
        self.events.append(("tool_result", step, tool, result))

    async def on_side_effect(self, *, step, tool, effect):
        self.events.append(("side_effect", step, tool, effect))


def user_actions(actions):
    """A node's actions minus the compiler's own enter pre-action."""
    return [a for a in actions or [] if a.get("type") != "prosper_enter_step"]


def load(path) -> dict:
    return json.loads(Path(path).read_text())


def minimal(**overrides) -> dict:
    """A valid two-step agent, adjusted by overrides."""
    doc = {
        "name": "Mini",
        "initial_node": "a",
        "persona": "You are a test agent.",
        "nodes": [
            {
                "name": "a",
                "task_messages": [{"role": "developer", "content": "Say hi."}],
                "edges": [
                    {
                        "function": "go_b",
                        "description": "Go to b.",
                        "target": "b",
                        "properties": {"x": {"type": "string"}},
                        "required": ["x"],
                    }
                ],
            },
            {"name": "b", "task_messages": [{"role": "developer", "content": "Bye."}], "end": True},
        ],
    }
    doc.update(overrides)
    return doc


def fake_llm(replies: list[str]):
    """The agent's LLM service class, answering each inference with the next reply (no network)."""
    from pipecat.frames.frames import LLMTextFrame
    from pipecat.services.openai.llm import OpenAILLMService

    class _Fake(OpenAILLMService):
        async def _process_context(self, context):
            await self.push_frame(LLMTextFrame(replies.pop(0) if replies else "Okay."))

    def create(model, api_key=None, ask_first=None):
        return _Fake(api_key="test", settings=OpenAILLMService.Settings(model=model))

    return create


def fake_seed_calls(monkeypatch, agent_id: str):
    """Simulated calls without a model, for the gate and the copilot's `simulate`. Every call does what its
    seed expects, except those in `.bad`: {(seed id, "before" | "after"): how many of its calls fail}.
    `.made` lists the calls. `.paths` {seed id: [steps]} is where its calls go, every step unless named. "before" is
    the agent's draft as it is now. `.went` {(seed id, side): [(event type, data)]} is what happened in their calls,
    instead of what they expect. `.live` {seed id: [Event]}: a call from the Test callers list plays these events, one
    every `.pace` seconds, for somebody who watches it. The copilot also gets its older
    tools and no limit on calls, which the recorded runs need."""
    import asyncio

    from app import store
    from app.db import session_scope
    from copilot import callers, gate, tools
    from harness.seeds import seed_hash

    with session_scope() as s:
        base = store.config_hash(store.config_at(s, agent_id, "draft"))

    async def fake(agent_id, config, spec, *, seed_id, purpose="test", meta=None, on_start=None, on_call=None):
        if on_start:
            on_start()
        await asyncio.sleep(0)
        side = "before" if store.config_hash(config) == base else "after"
        fake.made.append((seed_id, side))
        fails = fake.bad.get((seed_id, side), 0) > 0
        if fails:
            fake.bad[(seed_id, side)] -= 1
        ends = [n.name for n in config.nodes if n.end and n.id in (spec.expect.end_steps or [n.id])]
        ends = ends or [n.name for n in config.nodes if n.end]  # the step they expect asks "anything else?" by now
        effects = [{"kind": k} for k, n in spec.expect.side_effects.items() for _ in range(n)]
        went = fake.went.get((seed_id, side), [])
        if went:
            effects = [data for type_, data in went if type_ == "side_effect"]
        with session_scope() as s:
            key = store.save_snapshot(s, config)
            call_id = store.create_call(
                s,
                agent_id=agent_id,
                version_number=None,
                source="simulated",
                persona=seed_id,
                meta={**(meta or {}), "config_hash": key},
            ).id
        live = fake.live.get(seed_id, []) if on_call else []
        if on_call:
            on_call(call_id)
        for i, e in enumerate(live, start=1):
            await asyncio.sleep(fake.pace)
            with session_scope() as s:
                store.add_event(s, call_id, seq=i, type=e.type, step=e.step, data=e.data)
        with session_scope() as s:
            store.finish_call(
                s,
                call_id,
                outcome="hung_up" if fails else "completed",
                end_step=ends[0],
                collected={k: "given" if v == "*" else v for k, v in spec.expect.collected.items()},
                meta={"side_effects": effects},
            )
            found = {"tool": "lookup_patient", "result": {"found": True}}  # as the seeded agent's rules want it
            if not live:
                store.add_event(s, call_id, seq=0, type="tool_result", step=None, data=found)
                for i, step in enumerate(fake.paths.get(seed_id, [n.name for n in config.nodes]), start=1):
                    store.add_event(s, call_id, seq=i, type="step_entered", step=step, data={})
            for i, (type_, data) in enumerate(went, start=100):
                store.add_event(s, call_id, seq=i, type=type_, step=None, data=data)
            store.add_seed_run(
                s,
                call_id=call_id,
                agent_id=agent_id,
                config_hash=key,
                seed_hash=seed_hash(spec),
                cost_usd=0.01,
                seed_id=seed_id,
                purpose=purpose,
            )
        return call_id

    fake.made, fake.bad, fake.paths, fake.went, fake.live, fake.pace = [], {}, {}, {}, {}, 0.0
    monkeypatch.setattr(gate, "run_seed", fake)
    monkeypatch.setattr(tools, "run_seed", fake)
    monkeypatch.setattr(tools, "MAX_REHEARSALS", 100)
    monkeypatch.setattr(tools, "OFFERED", tuple(dict.fromkeys(tools.OFFERED + tools.OLD)))
    monkeypatch.setattr(callers, "run_seed", fake)
    return fake


def import_calls(monkeypatch) -> int:
    """Store the tests' own production calls: 79 of the clinic scheduler, frozen in fixtures/calls. The app's
    own, in data/, can change without breaking a test."""
    from app.db import session_scope
    from app.synthetic import import_synthetic_calls

    with monkeypatch.context() as m, session_scope() as s:
        m.setenv("PROSPER_SYNTHETIC", "1")
        return import_synthetic_calls(s, Path(__file__).parent / "fixtures" / "calls")
