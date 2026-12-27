#
# Graph validation: the MEANING checks Pydantic does not do.
#
# Errors block compiling (and so test calls and simulations). Warnings never block.
# Saving a draft is never blocked: the API returns the problems next to the draft.
#

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from typing import Literal, Optional

from pydantic import BaseModel

from mocks.tools import TOOL_NAMES

from .graph import reachable, successors
from .ids import all_ids
from .inputs import find_placeholders, iter_text_fields
from .rules.refs import incomplete, missing_refs
from .schema import AgentConfig, Edge

FUNCTION_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

# Function names Pipecat registers itself (pipecat CANCEL_ASYNC_TOOL_NAME); a transition
# with one of these names fails to register at call time.
RESERVED_FUNCTION_NAMES = frozenset({"cancel_async_tool_call"})

# Action types a step may use in pre_actions / post_actions (Flows' built-ins that need
# no code). `text` is required for tts_say, optional for end_conversation.
ACTION_TYPES = ("tts_say", "end_conversation")

# JSON Schema types OpenAI accepts in a function parameter schema.
JSON_SCHEMA_TYPES = frozenset({"string", "number", "integer", "boolean", "array", "object", "null"})

# Chat roles a task message may use.
MESSAGE_ROLES = ("system", "developer", "user", "assistant")

# Codes, for reference by the UI and tests.
ERROR_CODES = (
    "no_steps",
    "missing_start",
    "duplicate_step",
    "duplicate_id",
    "unknown_target",
    "unknown_tool",
    "invalid_function_name",
    "required_not_in_properties",
    "requires_unknown_tool",
    "requires_missing_tool",
    "requires_on_global",
    "duplicate_name",
    "undeclared_input",
    "reserved_name",
    "invalid_action",
    "invalid_field_schema",
    "invalid_role",
)
WARNING_CODES = (
    "unreachable_step",
    "dead_end",
    "no_way_to_end",
    "end_step_has_transitions",
    "incoming_with_inputs",
    "rule_broken",
    "rule_incomplete",
)


class Problem(BaseModel):
    severity: Literal["error", "warning"]
    code: str
    message: str
    step: Optional[str] = None
    transition: Optional[str] = None


def _err(code: str, message: str, step: Optional[str] = None, transition: Optional[str] = None) -> Problem:
    return Problem(severity="error", code=code, message=message, step=step, transition=transition)


def _warn(code: str, message: str, step: Optional[str] = None, transition: Optional[str] = None) -> Problem:
    return Problem(severity="warning", code=code, message=message, step=step, transition=transition)


def has_errors(problems: Iterable[Problem]) -> bool:
    return any(p.severity == "error" for p in problems)


def check_structure(config: AgentConfig) -> Iterator[Problem]:
    """There is a start step, and step names and ids are unique."""
    names = [n.name for n in config.nodes]
    if not config.nodes:
        yield _err("no_steps", "The agent has no steps.")
    elif not config.initial_node:
        yield _err("missing_start", "No start step is set.")
    elif config.initial_node not in names:
        yield _err("missing_start", f"The start step '{config.initial_node}' does not exist.")

    for name, count in Counter(names).items():
        if count > 1:
            yield _err("duplicate_step", f"{count} steps are named '{name}'. Step names must be unique.", step=name)

    # Ids are assigned on load when missing, so only an explicit repeat is left here.
    for id_, count in Counter(all_ids(config)).items():
        if count > 1:
            owners = [n.name for n in config.nodes if n.id == id_] or [
                n.name for n in config.nodes for e in n.edges if e.id == id_
            ]
            yield _err(
                "duplicate_id",
                f"{count} steps or transitions share the id '{id_}'. Ids must be unique in the agent.",
                step=owners[0] if owners else None,
            )


def _check_edge(edge: Edge, step: Optional[str], known: set[str]) -> Iterator[Problem]:
    where = f"in step '{step}'" if step else "in the global transitions"
    if not FUNCTION_NAME_RE.match(edge.function or ""):
        yield _err(
            "invalid_function_name",
            f"Transition name '{edge.function}' {where} must be 1 to 64 letters, digits, '_' or '-'.",
            step=step,
            transition=edge.function,
        )
    elif edge.function in RESERVED_FUNCTION_NAMES:
        yield _err(
            "reserved_name",
            f"Transition name '{edge.function}' {where} is reserved by Pipecat. Pick another name.",
            step=step,
            transition=edge.function,
        )
    if edge.target not in known:
        yield _err(
            "unknown_target",
            f"Transition '{edge.function}' {where} goes to '{edge.target}', which is not a step.",
            step=step,
            transition=edge.function,
        )
    props = edge.properties or {}
    for field, schema in props.items():
        problem = _field_schema_problem(schema)
        if problem:
            yield _err(
                "invalid_field_schema",
                f"Field '{field}' of transition '{edge.function}' {where}: {problem}",
                step=step,
                transition=edge.function,
            )
    for field in edge.required:
        if field not in props:
            yield _err(
                "required_not_in_properties",
                f"Transition '{edge.function}' {where} requires '{field}', which is not one of its fields.",
                step=step,
                transition=edge.function,
            )


def check_transitions(config: AgentConfig) -> Iterator[Problem]:
    """Every transition (step and global) has a valid name, target and fields."""
    known = {n.name for n in config.nodes}
    for node in config.nodes:
        for edge in node.edges:
            yield from _check_edge(edge, node.name, known)
    for edge in config.global_edges:
        yield from _check_edge(edge, None, known)


def check_tools(config: AgentConfig) -> Iterator[Problem]:
    """Steps use tools that exist."""
    for node in config.nodes:
        for tool in node.tools:
            if tool not in TOOL_NAMES:
                yield _err("unknown_tool", f"Step '{node.name}' uses unknown tool '{tool}'.", step=node.name)


def check_requires(config: AgentConfig) -> Iterator[Problem]:
    """A transition only waits for tools its own step offers, or it could never be taken."""
    for node in config.nodes:
        for edge in node.edges:
            for tool in dict.fromkeys(edge.requires):
                if tool not in TOOL_NAMES:
                    yield _err(
                        "requires_unknown_tool",
                        f"Transition '{edge.function}' in step '{node.name}' waits for '{tool}', which is not a tool.",
                        step=node.name,
                        transition=edge.function,
                    )
                elif tool not in node.tools:
                    yield _err(
                        "requires_missing_tool",
                        f"Transition '{edge.function}' in step '{node.name}' waits for '{tool}', but the step does "
                        "not have that tool, so it could never be taken.",
                        step=node.name,
                        transition=edge.function,
                    )
    for edge in config.global_edges:
        if edge.requires:
            yield _err(
                "requires_on_global",
                f"Global transition '{edge.function}' cannot wait for a tool: it can be taken from any step.",
                transition=edge.function,
            )


def check_message_roles(config: AgentConfig) -> Iterator[Problem]:
    """Task messages use chat roles the model accepts."""
    for node in config.nodes:
        for i, message in enumerate(node.task_messages):
            if message.role not in MESSAGE_ROLES:
                yield _err(
                    "invalid_role",
                    f"Step '{node.name}' task_messages[{i}] has role '{message.role}'; "
                    f"use one of {', '.join(MESSAGE_ROLES)}.",
                    step=node.name,
                )


def check_actions(config: AgentConfig) -> Iterator[Problem]:
    """Before and after actions can run."""
    for node in config.nodes:
        for kind in ("pre_actions", "post_actions"):
            for i, action in enumerate(getattr(node, kind)):
                problem = _action_problem(action)
                if problem:
                    yield _err(
                        "invalid_action",
                        f"Step '{node.name}' {kind}[{i}]: {problem}",
                        step=node.name,
                    )


def check_inputs(config: AgentConfig) -> Iterator[Problem]:
    """Placeholders name declared call inputs, and incoming agents declare none."""
    declared = {i.name for i in config.inputs}
    for step, field, text in iter_text_fields(config):
        for ph in find_placeholders(text):
            if ph not in declared:
                where = f"step '{step}' {field}" if step else "the persona"
                yield _err(
                    "undeclared_input",
                    f"'{{{{{ph}}}}}' in {where} is not a declared call input.",
                    step=step,
                )

    if config.direction == "incoming" and config.inputs:
        names = ", ".join(i.name for i in config.inputs)
        yield _warn(
            "incoming_with_inputs",
            f"This agent takes incoming calls, so nothing is known before a call, but it declares call inputs ({names}). "
            "Remove them, or import the agent as outgoing.",
        )


def check_names(config: AgentConfig) -> Iterator[Problem]:
    """Names are unique per step across its transitions, the global transitions and its tools."""
    global_names = [g.function for g in config.global_edges]
    for name, count in Counter(global_names).items():
        if count > 1:
            yield _err(
                "duplicate_name",
                f"{count} global transitions are named '{name}'. Names must be unique.",
                transition=name,
            )
    global_set = set(global_names)
    for node in config.nodes:
        own_names = [e.function for e in node.edges]
        tool_set = set(node.tools)
        for name, count in Counter(own_names).items():
            if count > 1:
                yield _err(
                    "duplicate_name",
                    f"{count} transitions in step '{node.name}' are named '{name}'. Names must be unique in a step.",
                    step=node.name,
                    transition=name,
                )
        for name in dict.fromkeys(own_names):
            if name in global_set:
                yield _err(
                    "duplicate_name",
                    f"Transition '{name}' in step '{node.name}' has the same name as a global transition.",
                    step=node.name,
                    transition=name,
                )
            if name in tool_set:
                yield _err(
                    "duplicate_name",
                    f"Transition '{name}' in step '{node.name}' has the same name as a tool the step uses.",
                    step=node.name,
                    transition=name,
                )
        for name in dict.fromkeys(global_names):
            if name in tool_set:
                yield _err(
                    "duplicate_name",
                    f"Global transition '{name}' has the same name as a tool step '{node.name}' uses.",
                    step=node.name,
                    transition=name,
                )


def _looping(config: AgentConfig) -> set[str]:
    """Steps from which every walk goes on forever: searched backwards from where a call can stop.

    That is an end step, or a step with nowhere to go. The latter has its own problem (dead_end, unknown_target),
    so the steps before it are not reported as well. As for dead_end, a global transition is not a way out.
    """
    own = successors(config, include_global=False)
    before: dict[str, list[str]] = {name: [] for name in own}
    for name, targets in own.items():
        for target in targets:
            before[target].append(name)
    looping = set(own)
    for node in config.nodes:
        if (node.end or not own[node.name]) and node.name in looping:
            looping -= reachable(before, node.name)
    return looping


def check_flow(config: AgentConfig) -> Iterator[Problem]:
    """Warnings: steps no call reaches, steps with no way on or a pointless one, and loops with no way out."""
    if any(n.name == config.initial_node for n in config.nodes):
        reached = reachable(successors(config), config.initial_node)
        looping = _looping(config)
        for node in config.nodes:
            if node.name not in reached:
                yield _warn("unreachable_step", f"No path from the start reaches step '{node.name}'.", step=node.name)
            elif node.name in looping:
                apart = ", apart from the global transitions" if config.global_edges else ""
                yield _warn(
                    "no_way_to_end",
                    f"From step '{node.name}' a call can only go round in a loop: no path leads to a step that ends "
                    f"the call{apart}.",
                    step=node.name,
                )

    for node in config.nodes:
        if node.end and node.edges:
            yield _warn(
                "end_step_has_transitions",
                f"Step '{node.name}' ends the call, so its transitions are never used.",
                step=node.name,
            )
        elif not node.end and not node.edges:
            # A global transition alone does not count as a way forward.
            only_globals = " (only the global transitions)" if config.global_edges else ""
            yield _warn(
                "dead_end",
                f"Step '{node.name}' has no way forward of its own{only_globals} and does not end the call.",
                step=node.name,
            )


def check_rules(config: AgentConfig) -> Iterator[Problem]:
    """Warnings: rules that cannot be checked."""
    for rule in config.rules:
        name = f"The rule '{rule.text or rule.id}'"
        lacking = incomplete(rule)
        if lacking:
            yield _warn("rule_incomplete", f"{name} is not being checked: {lacking}")
        gone = missing_refs(rule, config)
        if gone:
            yield _warn("rule_broken", f"{name} is not being checked: it names {', '.join(gone)}, which is gone.")


# In this order: the UI lists problems as they come.
CHECKS: tuple[Callable[[AgentConfig], Iterator[Problem]], ...] = (
    check_structure,
    check_transitions,
    check_tools,
    check_requires,
    check_message_roles,
    check_actions,
    check_inputs,
    check_names,
    check_flow,
    check_rules,
)


def validate(config: AgentConfig) -> list[Problem]:
    """Every problem in the agent, errors first in graph order, then warnings."""
    problems = [p for check in CHECKS for p in check(config)]
    return sorted(problems, key=lambda p: 0 if p.severity == "error" else 1)


def _field_schema_problem(schema: object) -> Optional[str]:
    """Why a transition field's JSON Schema would be rejected by the LLM API, or None."""
    if not isinstance(schema, dict):
        return 'a field must be a JSON Schema object such as {"type": "string"}.'
    if "type" not in schema:
        return None
    kind = schema["type"]
    kinds = kind if isinstance(kind, list) else [kind]
    bad = [k for k in kinds if not isinstance(k, str) or k not in JSON_SCHEMA_TYPES]
    if bad or not kinds:
        return f"type {kind!r} is not one of {', '.join(sorted(JSON_SCHEMA_TYPES))}."
    if "array" in kinds and "items" in schema:
        if not isinstance(schema["items"], dict):
            return "'items' must be a JSON Schema object."
        inner = _field_schema_problem(schema["items"])
        if inner:
            return f"items: {inner}"
    return None


def _action_problem(action: object) -> Optional[str]:
    """Why a pre/post action cannot run, or None."""
    if not isinstance(action, dict):
        return "an action must be an object with a 'type'."
    kind = action.get("type")
    if kind not in ACTION_TYPES:
        return f"unknown action type {kind!r}; use one of {', '.join(ACTION_TYPES)}."
    text = action.get("text")
    if kind == "tts_say" and (not isinstance(text, str) or not text.strip()):
        return "tts_say needs a non-empty 'text'."
    if kind == "end_conversation" and text is not None and not isinstance(text, str):
        return "end_conversation 'text' must be a string."
    return None
