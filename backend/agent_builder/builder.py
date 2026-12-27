#
# AgentBuilder: compiles a declarative agent into Pipecat Flows objects.
#
#   JSON -> AgentConfig -> validate -> substitute {{inputs}} -> Flows NodeConfigs
#                                                             + global functions
#
# One builder is one call: it owns that call's private mock dataset (book/cancel
# mutate it) and its hooks object. The voice bot and the text harness both use it:
#
#   compiled = AgentBuilder(config, inputs=..., hooks=...).compile()
#   flow_manager = FlowManager(..., global_functions=compiled.global_functions)
#   await compiled.initialize(flow_manager)      # Flows sets the start node; its enter action emits on_step
#
# Handlers:
#   step transition  -> (result, next_node). Nothing is recorded yet: the next node carries an
#                       "enter" pre-action that, when Flows actually sets that node, does
#                       state.update(args), on_transition(global=False), on_step. A transition
#                       Flows drops (two transition calls in one LLM response: only the last
#                       pending one is set) records nothing.
#   global transition-> same, with global=True and the current step as `from`
#   step tool        -> on_tool_call, run the mock tool, on_tool_result, on_side_effect per thing the
#                       tool changed (book, cancel), (result, None): stays on the step
#
# Names are unique per step across its transitions, the globals and its tools
# (error `duplicate_name`), so every global is a plain FlowManager global.
#
# Handlers resolve by NAME against the step the call is on (flow_manager.current_node),
# never against the step that built them: Pipecat can keep the handler registered for a
# name that stays advertised across steps (A -> B -> C with "advance" in both A and B),
# so A's handler may run while the call is on B.
#
# End steps advertise no step transitions (tools stay). Flows offers its global functions
# on every node and has no per-node opt-out, so an end step still advertises the globals;
# a transition called while the call is on an end step (a global, or a stale handler) is
# ignored, and the end step's end_conversation post action ends the call regardless.
#
# End steps always finish with end_conversation (appended when explicit post_actions lack it).
#

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

from loguru import logger
from pipecat_flows import FlowManager, FlowsFunctionSchema, NodeConfig

from mocks.dataset import new_dataset
from mocks.tools import TOOLS, effects_since, run_tool, tool_succeeded

from .inputs import apply_inputs
from .schema import AgentConfig, Edge, Node
from .validation import Problem, has_errors, validate

# Custom Flows action type that records entering a step (runs inline in _set_node).
ENTER_ACTION = "prosper_enter_step"

# The role used for steps without an override when the agent persona is empty but some
# step overrides it: Flows skips an empty role, so the override would otherwise leak.
NEUTRAL_ROLE = "You are a helpful, concise phone agent."

# Why a transition is refused while the other person has said nothing in this step.
ASK_FIRST = (
    "Ask first. The other person has said nothing since this step began: "
    "ask this step's question, then stop and wait for their answer. Use only what they say."
)


class AgentValidationError(ValueError):
    """The agent has validation errors, so it cannot be compiled or run."""

    def __init__(self, problems: list[Problem]):
        self.problems = problems
        errors = [p for p in problems if p.severity == "error"]
        super().__init__(f"Agent has {len(errors)} error(s): " + "; ".join(f"[{p.code}] {p.message}" for p in errors))


class BuilderHooks:
    """Async callbacks the compiled flow calls. Subclass and override what you need.

    All methods are no-ops here. The recorder (voice and text) implements them.
    """

    async def on_step(self, step: str) -> None:
        """A step is being entered (the initial one, or the target of a transition)."""

    async def on_transition(
        self,
        *,
        from_step: Optional[str],
        to_step: str,
        function: str,
        fields: dict,
        is_global: bool,
        transition_id: Optional[str] = None,
    ) -> None:
        """A transition function was called. `fields` are the collected arguments."""

    async def on_tool_call(self, *, step: str, tool: str, args: dict) -> None:
        """A step tool was called, before it runs."""

    async def on_tool_result(self, *, step: str, tool: str, result: dict) -> None:
        """A step tool returned. The flow stays on `step`."""

    async def on_transition_refused(
        self,
        *,
        step: Optional[str],
        function: str,
        transition_id: Optional[str],
        code: str,
        missing: list[str],
    ) -> None:
        """The model tried a transition and was told no; the call stays on `step`. `code` is
        "needs_tool" (`missing` names the tools) or "needs_answer" (the other person has to speak)."""

    async def on_side_effect(self, *, step: str, tool: str, effect: dict) -> None:
        """A tool changed the call's dataset (after its on_tool_result). `effect` has a `kind`
        (appointment_booked, appointment_cancelled) and the ids involved."""


@dataclass
class CompiledAgent:
    """What a caller needs to run the agent in a FlowManager."""

    initial_step: str
    initial_node: NodeConfig
    global_functions: list[FlowsFunctionSchema]
    hooks: BuilderHooks
    ask_first: Callable[[list], Optional[str]]  # AgentBuilder.ask_first, for the LLM (app/llm.py)

    async def initialize(self, flow_manager: FlowManager) -> None:
        """Start the flow at the start step (its enter pre-action emits on_step)."""
        await flow_manager.initialize(self.initial_node)


def _other_party_turns(flow_manager: Any) -> Optional[int]:
    """How many non-empty user messages (the caller, or the person the agent phoned) the LLM
    context holds; text and voice calls both put the other party's words there. None when
    there is no context to look at (nothing to guard against)."""
    get_context = getattr(flow_manager, "get_current_context", None)
    if get_context is None:
        return None
    try:
        messages = get_context()
    except Exception:  # no context aggregator
        return None
    return _user_turns(messages)


def _user_turns(messages: Optional[list]) -> int:
    return sum(1 for m in messages or [] if isinstance(m, dict) and m.get("role") == "user" and m.get("content"))


class AgentBuilder:
    """Builds a runnable Pipecat Flows graph from a declarative AgentConfig."""

    def __init__(
        self,
        config: AgentConfig,
        *,
        inputs: Optional[Mapping[str, Any]] = None,
        hooks: Optional[BuilderHooks] = None,
        dataset: Optional[dict] = None,
    ):
        problems = validate(config)
        if has_errors(problems):
            raise AgentValidationError(problems)
        self.config = config  # as authored (placeholders intact)
        self.problems = problems  # warnings only, at this point
        # Raises MissingInputError before anything else happens.
        self.resolved = apply_inputs(config, inputs)
        self.hooks = hooks or BuilderHooks()
        self._entered: Optional[Node] = None  # the current step
        # The other party's turn count when the current step was entered (the wider guard).
        self._turns_at_entry: Optional[int] = None
        # Tools that have succeeded since the current step was entered (Edge.requires).
        self._succeeded: set[str] = set()
        self.dataset = dataset if dataset is not None else new_dataset()

        self._nodes_by_name: dict[str, Node] = {n.name: n for n in self.resolved.nodes}
        self._any_role_override = any(n.role_message for n in self.resolved.nodes)

    # ---- loading -----------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict, **kwargs: Any) -> AgentBuilder:
        return cls(AgentConfig.from_dict(data), **kwargs)

    @classmethod
    def from_json(cls, path: Union[str, Path], **kwargs: Any) -> AgentBuilder:
        data = json.loads(Path(path).read_text())
        return cls.from_dict(data, **kwargs)

    # ---- compilation -------------------------------------------------------
    def compile(self) -> CompiledAgent:
        return CompiledAgent(
            initial_step=self.resolved.initial_node,
            initial_node=self.build_initial_node(),
            global_functions=self.global_functions(),
            hooks=self.hooks,
            ask_first=self.ask_first,
        )

    def build_initial_node(self) -> NodeConfig:
        """The entry NodeConfig; downstream nodes are built lazily on transition."""
        return self.build_node(self.resolved.initial_node)

    def global_functions(self) -> list[FlowsFunctionSchema]:
        """Globals to pass as FlowManager(global_functions=...)."""
        return [self._make_transition_function(edge, None) for edge in self.resolved.global_edges]

    def build_node(self, name: str, via: Optional[dict] = None) -> NodeConfig:
        """The NodeConfig for step `name`. `via` is the transition that leads there (None for the start)."""
        node = self._nodes_by_name[name]
        functions: list[FlowsFunctionSchema] = (
            [] if node.end else [self._make_transition_function(edge, node.name) for edge in node.edges]
        )
        for tool in dict.fromkeys(node.tools):
            functions.append(self._make_tool_function(tool, node.name))

        role = node.role_message or self.resolved.persona
        if not role and self._any_role_override:
            role = NEUTRAL_ROLE
        node_config: NodeConfig = {
            "name": node.name,
            "role_message": role,
            "task_messages": [m.model_dump() for m in node.task_messages],
            "functions": functions,
        }
        enter = {"type": ENTER_ACTION, "handler": self._enter_step, "step": node.name, "via": via}
        node_config["pre_actions"] = [enter, *node.pre_actions]
        post = list(node.post_actions)
        if node.end:
            # Actions after end_conversation never run; make sure it is there.
            cut = next((i for i, a in enumerate(post) if a.get("type") == "end_conversation"), None)
            post = post[: cut + 1] if cut is not None else [*post, {"type": "end_conversation"}]
        if post:
            node_config["post_actions"] = post
        return node_config

    async def _enter_step(self, action: dict, flow_manager: FlowManager) -> None:
        """Flows is setting this step's node: record the transition (if any) and the step."""
        via = action.get("via")
        self._entered = self._nodes_by_name[action["step"]]
        # A self-loop (a retry) stays in the same step: what the other person said since the
        # step first began still counts, so the step is not asked all over again.
        if not (via and via.get("from_step") == action["step"]):
            self._turns_at_entry = _other_party_turns(flow_manager)
        # A retry does start the tools over: a match found before it says nothing about the new try.
        self._succeeded = set()
        if via:
            fields = dict(via["fields"])
            # Persist what was collected so later steps (and the call record) can use it.
            flow_manager.state.update(fields)
            await self.hooks.on_transition(
                from_step=via["from_step"],
                to_step=action["step"],
                function=via["function"],
                fields=fields,
                is_global=via["is_global"],
                transition_id=via["transition_id"],
            )
        await self.hooks.on_step(action["step"])

    def ask_first(self, messages: list) -> Optional[str]:
        """What to tell the model when every transition would be refused for want of an answer (_take_transition):
        the step has no tools, and the other person has said nothing since it began. None when it may call
        something, on the first step and on end steps. `messages` is the LLM context."""
        step = self._entered
        if step is None or step.end or step.tools or not self._turns_at_entry:
            return None
        return ASK_FIRST if _user_turns(messages) <= self._turns_at_entry else None

    def _current_step(self, flow_manager: FlowManager, fallback: Optional[str]) -> Optional[str]:
        """The step the call is on (where the model made the function call)."""
        current = getattr(flow_manager, "current_node", None)
        return current if current in self._nodes_by_name else fallback

    async def _dispatch(self, name: str, args: dict, flow_manager: FlowManager, owner: Optional[str]):
        """Run function `name` as the step the call is on defines it."""
        step = self._current_step(flow_manager, owner)
        node = self._nodes_by_name.get(step) if step else None
        if node is not None:
            edge = next((e for e in node.edges if e.function == name), None)
            if edge is not None:
                return await self._take_transition(edge, step, False, args, flow_manager)
            if name in node.tools and name in TOOLS:
                return await self._run_tool(name, step, args)
        edge = next((e for e in self.resolved.global_edges if e.function == name), None)
        if edge is not None:
            return await self._take_transition(edge, step, True, args, flow_manager)
        logger.warning(f"[{name}] is not a function of step {step}; ignored")
        return {"status": "ignored", "reason": f"'{name}' is not available in this step"}, None

    async def _take_transition(
        self, edge: Edge, from_step: Optional[str], is_global: bool, args: dict, flow_manager: FlowManager
    ):
        node = self._nodes_by_name.get(from_step) if from_step else None
        if node is not None and node.end:
            logger.info(f"[{edge.function}] called on end step {from_step}; ignored")
            return {"status": "ignored", "reason": "the call is ending"}, None
        # The guards. `requires`: the step's tools must have done their job first, whatever the
        # model believes. The other one: a transition records what the other person said in this step, so none is
        # taken unless they have said something since the step began (step and global
        # transitions alike; an emergency or a transfer also needs their words). Before their
        # first words at all, that is the first-turn guard. A transition that had its required
        # tools succeed is backed by a result, so it needs no new words: a caller who said
        # everything one step earlier is not asked again. The call stays on the step.
        turns = _other_party_turns(flow_manager)
        if turns is not None and turns == 0:
            return await self._refuse(
                edge,
                from_step,
                "Wait for their answer. The other person has not said anything yet: "
                "say your line for this step, then stop and let them reply.",
            )
        missing = [t for t in edge.requires if t not in self._succeeded]
        if missing:
            tools = " and ".join(missing)
            return await self._refuse(
                edge,
                from_step,
                f"Not yet: {tools} {'has' if len(missing) == 1 else 'have'} not succeeded in this step. "
                f"Do not tell the other person it is done. If you have the details, call {tools} now, check the "
                "result, then try this again. If a detail is missing, ask for it. If the tool keeps failing, say "
                "you could not complete it and use another way out of this step.",
                missing=missing,
            )
        no_new_words = turns is not None and self._turns_at_entry is not None and turns <= self._turns_at_entry
        if no_new_words and not edge.requires:
            return await self._refuse(
                edge,
                from_step,
                ASK_FIRST,
            )
        fields = dict(args or {})
        logger.info(
            f"[{edge.function}] {from_step} -> {edge.target}{' (global)' if is_global else ''} | collected: {fields}"
        )
        # Recorded (state, on_transition, on_step) only when Flows sets the node.
        via = {
            "from_step": from_step,
            "function": edge.function,
            "fields": fields,
            "is_global": is_global,
            "transition_id": edge.id,
        }
        next_node = self.build_node(edge.target, via=via)
        return {"status": "success", **fields}, next_node

    async def _refuse(self, edge: Edge, step: Optional[str], reason: str, missing: Optional[list[str]] = None):
        code = "needs_tool" if missing else "needs_answer"
        logger.info(f"[{edge.function}] refused in {step}: {code} {missing or ''}")
        await self.hooks.on_transition_refused(
            step=step, function=edge.function, transition_id=edge.id, code=code, missing=missing or []
        )
        return {"status": "refused", "reason": reason}, None

    async def _run_tool(self, tool_name: str, step: str, args: dict):
        call_args = dict(args or {})
        await self.hooks.on_tool_call(step=step, tool=tool_name, args=call_args)
        n_effects = len(self.dataset.get("effects", []))
        result = await run_tool(tool_name, self.dataset, call_args)
        logger.info(f"[tool {tool_name}] in {step} | args: {call_args} | result: {result}")
        if tool_succeeded(tool_name, result):
            self._succeeded.add(tool_name)
        await self.hooks.on_tool_result(step=step, tool=tool_name, result=result)
        for effect in effects_since(self.dataset, n_effects):
            await self.hooks.on_side_effect(step=step, tool=tool_name, effect=effect)
        return result, None  # a tool never moves the call to another step

    def _make_transition_function(self, edge: Edge, step: Optional[str]) -> FlowsFunctionSchema:
        """`step` is the owning step, or None for a global transition."""
        name = edge.function

        async def handler(args: dict, flow_manager: FlowManager):
            return await self._dispatch(name, args, flow_manager, step)

        description = edge.description
        if edge.requires:
            description = (
                f"{description} Only works after {' and '.join(edge.requires)} succeeded in this step.".strip()
            )
        return FlowsFunctionSchema(
            name=edge.function,
            description=description,
            properties=edge.properties,
            required=edge.required,
            handler=handler,
        )

    def _make_tool_function(self, tool_name: str, step: str) -> FlowsFunctionSchema:
        tool = TOOLS[tool_name]

        async def handler(args: dict, flow_manager: FlowManager):
            return await self._dispatch(tool_name, args, flow_manager, step)

        return FlowsFunctionSchema(
            name=tool.name,
            description=tool.description,
            properties=tool.properties,
            required=tool.required,
            handler=handler,
        )


def compile_agent(
    config: Union[AgentConfig, dict],
    *,
    inputs: Optional[Mapping[str, Any]] = None,
    hooks: Optional[BuilderHooks] = None,
    dataset: Optional[dict] = None,
) -> CompiledAgent:
    """One-shot helper: validate, substitute inputs and compile."""
    if isinstance(config, dict):
        config = AgentConfig.from_dict(config)
    return AgentBuilder(config, inputs=inputs, hooks=hooks, dataset=dataset).compile()
