#
# Edit ops: the changes a proposal is made of. Each one compiles to RFC 6902 JSON Patch over the
# agent document, so there is one way to change an agent (agent_builder/patch.py).
#
#   edit = compile_ops(config, "graph", [{"op": "set_requires", "transition": "tr_1", "tools": ["x"]}])
#   edit.config    the changed agent
#   edit.ops       the same ops with every step and transition named by id, and new ids filled in
#   edit.lines     each op as a sentence
#   edit.patch     the JSON Patch
#
# Ops may name a step by id or name, and a transition by id, name, or "step.name". What is stored
# uses ids, so a proposal can be compiled again on a newer draft after a rename.
#
# Removing a step says where its callers go instead, so no op leaves an arrow that leads nowhere.
#

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from agent_builder.inputs import find_placeholders, iter_text_fields
from agent_builder.patch import apply_patch
from agent_builder.schema import (
    MODELS,
    VOICES,
    AgentConfig,
    AgentInput,
    Edge,
    Guideline,
    Node,
    Rule,
    TaskMessage,
    voice_name,
)
from agent_builder.validation import RESERVED_FUNCTION_NAMES

# "change" takes every op. The others are one kind of change each: the recorded turns propose with them. A "restore" is a version and has no ops to compile.
Kind = Literal["graph", "rules", "guidelines", "build", "change", "restore"]


class OpError(ValueError):
    """An op cannot be applied: it names something that isn't there, or doesn't belong in this proposal."""

    def __init__(self, message: str, index: Optional[int] = None):
        super().__init__(message if index is None else f"op {index + 1}: {message}")
        self.message, self.index = message, index


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


StepRef = Annotated[str, Field(description="Step id or name.")]
TransitionRef = Annotated[
    str, Field(description="Transition id, or its name, or 'step.name' when several share the name.")
]
NewName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$", description="snake_case.")]
Properties = Annotated[
    dict[str, dict[str, Any]],
    Field(description='What it collects, as JSON Schema: {"slot": {"type": "string", "description": "..."}}'),
]


FromLines = Annotated[
    list[str], Field(description="Ids of the guideline lines this comes from. The app shows what each line led to.")
]


class SetName(_Op):
    """What the agent is called in the app."""

    op: Literal["set_name"]
    text: str = Field(min_length=1)


class AddInput(_Op):
    """Outgoing agents only: something known about the record before the call, used in texts as {{name}}."""

    op: Literal["add_input"]
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    label: str
    description: str = ""


class SetPersona(_Op):
    op: Literal["set_persona"]
    text: str
    from_lines: FromLines = []


class SetStart(_Op):
    op: Literal["set_start"]
    step: StepRef


class SetInstructions(_Op):
    """Replaces what the step tells the agent to do. Give the whole text."""

    op: Literal["set_instructions"]
    step: StepRef
    text: str


class SetTools(_Op):
    """Replaces the step's tools. Give the whole list."""

    op: Literal["set_tools"]
    step: StepRef
    tools: list[str]


class SetGuard(_Op):
    """Replaces when the agent should take the transition."""

    op: Literal["set_guard"]
    transition: TransitionRef
    text: str


class SetFields(_Op):
    """Replaces what the transition collects."""

    op: Literal["set_fields"]
    transition: TransitionRef
    properties: Properties
    required: list[str] = []


class SetRequires(_Op):
    """The tools of its step that must have succeeded before the transition can be taken. The runtime enforces it."""

    op: Literal["set_requires"]
    transition: TransitionRef
    tools: list[str]


class RetargetTransition(_Op):
    op: Literal["retarget_transition"]
    transition: TransitionRef
    target: StepRef


class NewStep(_Op):
    id: str = ""
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$", description="snake_case, unique in the agent.")
    instructions: str
    tools: list[str] = []
    end: bool = False
    from_lines: FromLines = []


class AddStep(NewStep):
    op: Literal["add_step"]


class NewTransition(_Op):
    id: str = ""
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$", description="snake_case, unique in its step.")
    guard: str = Field(description="When the agent should take it.")
    properties: Properties = {}
    required: list[str] = []
    requires: list[str] = []
    from_lines: FromLines = []


class AddTransition(NewTransition):
    """Add steps before the transitions that go to them."""

    op: Literal["add_transition"]
    step: Optional[str] = Field(description="Step id or name it leaves from, or null for one available everywhere.")
    target: StepRef


class InsertStep(_Op):
    """Puts a new step on a transition: it now goes to the new step, and `onward` goes from there to where it went."""

    op: Literal["insert_step"]
    transition: TransitionRef
    step: NewStep
    onward: NewTransition


class RenameStep(_Op):
    """Every arrow to it follows."""

    op: Literal["rename_step"]
    step: StepRef
    name: NewName


class RemoveStep(_Op):
    op: Literal["remove_step"]
    step: StepRef
    callers_go_to: Optional[str] = Field(
        description="Step id or name where the transitions into it lead from now on. Null only when nothing leads to it."
    )


class SetStepPersona(_Op):
    """Who the agent is in this one step, instead of the agent's persona. Null: the agent's persona again."""

    op: Literal["set_step_persona"]
    step: StepRef
    text: Optional[str]


class SetStepEnd(_Op):
    """Whether the call ends in this step. An end step has no transitions."""

    op: Literal["set_step_end"]
    step: StepRef
    end: bool


class Action(_Op):
    type: Literal["tts_say", "end_conversation"]
    text: Optional[str] = Field(default=None, description="The exact words that are said. Needed for tts_say.")


class SetStepActions(_Op):
    """Replaces what is always said or done when the step begins and after its first answer. Give both whole lists."""

    op: Literal["set_step_actions"]
    step: StepRef
    before: list[Action]
    after: list[Action]


class RenameTransition(_Op):
    op: Literal["rename_transition"]
    transition: TransitionRef
    name: NewName


class RemoveTransition(_Op):
    op: Literal["remove_transition"]
    transition: TransitionRef


class SetVoice(_Op):
    op: Literal["set_voice"]
    voice: str = Field(description="Name or id of one of the voices.")


class SetModel(_Op):
    """The model that plays the agent in calls."""

    op: Literal["set_model"]
    model: str


class SetInput(_Op):
    """Changes how an input is described. `name` is the input it is about and stays."""

    op: Literal["set_input"]
    name: str
    label: str
    description: str = ""


class RemoveInput(_Op):
    op: Literal["remove_input"]
    name: str


class AddGuideline(_Op):
    op: Literal["add_guideline"]
    id: str = ""
    text: str


class SetGuideline(_Op):
    op: Literal["set_guideline"]
    guideline: str
    text: str


class RemoveGuideline(_Op):
    op: Literal["remove_guideline"]
    guideline: str


class RewordGuideline(_Op):
    """By hand only: a line in other words. Its checks stay, and the app asks whether they still fit, until `fits`."""

    op: Literal["reword_guideline"]
    guideline: str
    text: str = Field(min_length=1)
    fits: bool = False


class AddRule(_Op):
    """In `a`, `b`, `when` and `good_endings`, steps and transitions may be given by name."""

    op: Literal["add_rule"]
    rule: Rule


class SetRule(_Op):
    """Replaces the rule with the same id."""

    op: Literal["set_rule"]
    rule: Rule


class RemoveRule(_Op):
    op: Literal["remove_rule"]
    rule: str


GraphOp = Annotated[
    Union[
        SetName,
        AddInput,
        SetPersona,
        SetStart,
        SetInstructions,
        SetTools,
        SetGuard,
        SetFields,
        SetRequires,
        RetargetTransition,
        AddStep,
        AddTransition,
        InsertStep,
        RenameStep,
        RemoveStep,
        SetStepPersona,
        SetStepEnd,
        SetStepActions,
        RenameTransition,
        RemoveTransition,
        SetVoice,
        SetModel,
        SetInput,
        RemoveInput,
    ],
    Field(discriminator="op"),
]
RuleOp = Annotated[Union[AddRule, SetRule, RemoveRule], Field(discriminator="op")]
GuidelineOp = Annotated[Union[AddGuideline, SetGuideline, RemoveGuideline], Field(discriminator="op")]

AnyOp = Annotated[Union[GraphOp, RuleOp, GuidelineOp], Field(discriminator="op")]

# What a person can change in a proposal by hand: each sets one thing, so the last one of its kind counts.
HandOp = Annotated[
    Union[
        SetInstructions,
        SetTools,
        SetGuard,
        RetargetTransition,
        SetName,
        SetPersona,
        SetVoice,
        SetModel,
        SetStart,
        AddGuideline,
        RewordGuideline,
        RemoveGuideline,
    ],
    Field(discriminator="op"),
]

_Written = Annotated[Union[AnyOp, RewordGuideline], Field(discriminator="op")]
_ADAPTERS: dict[str, TypeAdapter] = {
    "graph": TypeAdapter(GraphOp),
    "rules": TypeAdapter(RuleOp),
    "guidelines": TypeAdapter(GuidelineOp),
    "build": TypeAdapter(_Written),
    "change": TypeAdapter(_Written),
}


@dataclass
class Edit:
    config: AgentConfig
    ops: list[dict]
    lines: list[str]
    patch: list[dict]


# (prefix, owner, name) -> id, for the length of a copilot turn: a step it rehearsed and then proposed is the
# same step, so the calls it rehearsed with count for the proposal.
_book: ContextVar[Optional[dict[tuple, str]]] = ContextVar("ids given in this turn", default=None)


@contextmanager
def same_ids(book: dict[tuple, str]) -> Iterator[None]:
    token = _book.set(book)
    try:
        yield
    finally:
        _book.reset(token)


def compile_ops(config: AgentConfig, kind: Kind, ops: list[Any]) -> Edit:
    """Apply ops one after the other. Raises OpError naming the first bad one; nothing is half applied."""
    edit = Edit(config=config, ops=[], lines=[], patch=[])
    for i, raw in enumerate(ops):
        try:
            op = raw if isinstance(raw, _Op) else _ADAPTERS[kind].validate_python(raw)
        except ValidationError as e:
            first = e.errors(include_url=False)[0]
            where = ".".join(str(x) for x in first["loc"][1:])
            raise OpError(f"{where + ': ' if where else ''}{first['msg']}", i) from None
        try:
            op, patch, line = _COMPILE[type(op)](edit.config, op)
        except OpError as e:
            raise OpError(e.message, i) from None
        edit.config = AgentConfig.from_dict(apply_patch(edit.config.to_dict(), patch))
        edit.ops.append(op.model_dump(mode="json"))
        edit.lines.append(line)
        edit.patch += patch
    return edit


# ---- finding things ------------------------------------------------------------------------


def _step(config: AgentConfig, ref: str) -> tuple[int, Node]:
    for i, node in enumerate(config.nodes):
        if ref in (node.id, node.name):
            return i, node
    raise OpError(f"there is no step '{ref}'. The steps are {', '.join(n.name for n in config.nodes) or 'none yet'}.")


def _transition(config: AgentConfig, ref: str) -> tuple[str, Edge, Optional[Node]]:
    """(path in the document, the transition, the step it leaves from or None for a global one)."""
    rows = [(f"/nodes/{i}/edges/{j}", e, n) for i, n in enumerate(config.nodes) for j, e in enumerate(n.edges)]
    rows += [(f"/global_edges/{j}", e, None) for j, e in enumerate(config.global_edges)]
    found = [r for r in rows if r[1].id == ref] or [
        r for r in rows if ref in (r[1].function, f"{r[2].name if r[2] else 'global'}.{r[1].function}")
    ]
    if not found:
        raise OpError(f"there is no transition '{ref}'.")
    if len(found) > 1:
        names = ", ".join(f"{r[2].name if r[2] else 'global'}.{r[1].function}" for r in found)
        raise OpError(f"'{ref}' could be {names}. Use one of those, or the id.")
    return found[0]


def _line_of(items: list, ref: str, what: str) -> tuple[int, Any]:
    for i, item in enumerate(items):
        if item.id == ref:
            return i, item
    raise OpError(f"there is no {what} '{ref}'.")


def _new_id(prefix: str, *key: Optional[str]) -> str:
    # Random, not derived from the name: a rule about a deleted step must not attach to a new one.
    book = _book.get()
    fresh = f"{prefix}{secrets.token_hex(4)}"
    return fresh if book is None else book.setdefault((prefix, *key), fresh)


def _replace(path: str, value: Any) -> dict:
    return {"op": "replace", "path": path, "value": value}


def _add(path: str, value: Any) -> dict:
    return {"op": "add", "path": path, "value": value}


def _remove(path: str) -> dict:
    return {"op": "remove", "path": path}


# ---- one function per op: (the op by ids, its patch, its sentence) ---------------------------


def _meta(config: AgentConfig, lines: list[str]) -> dict:
    """Where a new thing comes from, for the document."""
    for ref in lines:
        _line_of(config.guidelines, ref, "guideline")
    return {"guideline_ids": lines} if lines else {}


def _set_name(config, op):
    return op, [_replace("/name", op.text)], f"Call the agent {op.text}"


def _outgoing_only(config: AgentConfig) -> None:
    if config.direction != "outgoing":
        raise OpError("people call this agent, so nothing is known before a call. Only outgoing agents have inputs.")


def _input(config: AgentConfig, name: str) -> tuple[int, AgentInput]:
    for i, one in enumerate(config.inputs):
        if one.name == name:
            return i, one
    raise OpError(f"there is no input '{name}'. The inputs are {', '.join(i.name for i in config.inputs) or 'none'}.")


def _add_input(config, op):
    _outgoing_only(config)
    if any(i.name == op.name for i in config.inputs):
        raise OpError(f"there is already an input '{op.name}'.")
    value = {"name": op.name, "label": op.label, "description": op.description or None, "required": True}
    return op, [_add("/inputs/-", value)], f"Know {op.label} before the call"


def _set_input(config, op):
    _outgoing_only(config)
    i, _ = _input(config, op.name)
    patch = [
        _replace(f"/inputs/{i}/label", op.label),
        _replace(f"/inputs/{i}/description", op.description or None),
    ]
    return op, patch, f"Describe the input {op.name} as {op.label}"


def _remove_input(config, op):
    i, one = _input(config, op.name)
    where = [
        step or "the agent's persona"
        for step, _, text in iter_text_fields(config)
        if op.name in find_placeholders(text)
    ]
    if where:
        raise OpError(
            f"{{{{{op.name}}}}} is still used in {', '.join(dict.fromkeys(where))}. Change those texts first."
        )
    return op, [_remove(f"/inputs/{i}")], f"Don't ask for {one.label or op.name} before the call"


def _set_voice(config, op):
    known = {name.lower(): i for i, (name, _) in VOICES.items()}
    voice = op.voice if op.voice in VOICES else known.get(op.voice.lower())
    if voice is None:
        raise OpError(f"there is no voice '{op.voice}'. The voices are {', '.join(n for n, _ in VOICES.values())}.")
    line = f"Speak with the voice {voice_name(voice)}"
    return op.model_copy(update={"voice": voice}), [_replace("/voice_id", voice)], line


def _set_model(config, op):
    if op.model not in MODELS:
        raise OpError(f"there is no model '{op.model}'. The models are {', '.join(MODELS)}.")
    return op, [_replace("/model", op.model)], f"Run on the model {op.model}"


def _set_persona(config, op):
    patch = [_replace("/persona", op.text)]
    if op.from_lines:
        patch.append(_add("/meta/guideline_ids", _meta(config, op.from_lines)["guideline_ids"]))
    return op, patch, "Write the agent's persona" if not config.persona else "Rewrite the agent's persona"


def _set_start(config, op):
    _, node = _step(config, op.step)
    return op.model_copy(update={"step": node.id}), [_replace("/initial_node", node.name)], f"Start in {node.name}"


def _messages(text: str) -> list[dict]:
    return [TaskMessage(content=text).model_dump()]


def _set_instructions(config, op):
    i, node = _step(config, op.step)
    patch = [_replace(f"/nodes/{i}/task_messages", _messages(op.text))]
    return op.model_copy(update={"step": node.id}), patch, f"Change what {node.name} tells the agent to do"


def _set_tools(config, op):
    i, node = _step(config, op.step)
    added = [t for t in op.tools if t not in node.tools]
    removed = [t for t in node.tools if t not in op.tools]
    parts = [f"give it {', '.join(added)}"] * bool(added) + [f"take away {', '.join(removed)}"] * bool(removed)
    line = f"In {node.name}, {' and '.join(parts) or 'keep the same tools'}"
    return op.model_copy(update={"step": node.id}), [_replace(f"/nodes/{i}/tools", op.tools)], line


def _leads_to(config: AgentConfig, name: str, but: Optional[int] = None) -> list[tuple[str, str]]:
    """What leads to a step: (path of the name, in words). `but`: leave out the transitions of that step."""
    out = [("/initial_node", "the start of the call")] if config.initial_node == name else []
    for i, node in enumerate(config.nodes):
        if i != but:
            out += [
                (f"/nodes/{i}/edges/{j}/target", f"{node.name}.{e.function}")
                for j, e in enumerate(node.edges)
                if e.target == name
            ]
    return out + [
        (f"/global_edges/{j}/target", f"global.{e.function}")
        for j, e in enumerate(config.global_edges)
        if e.target == name
    ]


def _rename_step(config, op):
    i, node = _step(config, op.step)
    if any(n.name == op.name for n in config.nodes if n is not node):
        raise OpError(f"a step called '{op.name}' already exists.")
    patch = [_replace(path, op.name) for path, _ in _leads_to(config, node.name)]
    done = op.model_copy(update={"step": node.id})
    return done, [_replace(f"/nodes/{i}/name", op.name), *patch], f"Rename the step {node.name} to {op.name}"


def _remove_step(config, op):
    i, node = _step(config, op.step)
    leading = _leads_to(config, node.name, but=i)
    line, to = f"Remove the step {node.name}", None
    if op.callers_go_to is not None:
        _, to = _step(config, op.callers_go_to)
        if to is node:
            raise OpError(f"callers can't go to {node.name}, the step that is removed.")
        line += f". Callers go to {to.name} instead" if leading else ""
    elif leading:
        words = ", ".join(what for _, what in leading)
        raise OpError(f"this still leads to {node.name}: {words}. Say in `callers_go_to` where callers go instead.")
    patch = [_replace(path, to.name) for path, _ in leading]
    done = op.model_copy(update={"step": node.id, "callers_go_to": to and to.id})
    return done, [*patch, _remove(f"/nodes/{i}")], line


def _set_step_persona(config, op):
    i, node = _step(config, op.step)
    line = f"Give {node.name} a persona of its own" if op.text else f"In {node.name}, use the agent's persona"
    patch = [_replace(f"/nodes/{i}/role_message", op.text or None)]
    return op.model_copy(update={"step": node.id}), patch, line


def _set_step_end(config, op):
    i, node = _step(config, op.step)
    if op.end and node.edges:
        names = ", ".join(e.function for e in node.edges)
        raise OpError(f"{node.name} can't end the call while transitions leave it: {names}. Remove them first.")
    line = f"End the call in {node.name}" if op.end else f"Don't end the call in {node.name}"
    return op.model_copy(update={"step": node.id}), [_replace(f"/nodes/{i}/end", op.end)], line


def _set_step_actions(config, op):
    i, node = _step(config, op.step)
    patch = [
        _replace(f"/nodes/{i}/{field}", [a.model_dump(exclude_none=True) for a in actions])
        for field, actions in (("pre_actions", op.before), ("post_actions", op.after))
    ]
    return op.model_copy(update={"step": node.id}), patch, f"Change what is always said in {node.name}"


def _rename_transition(config, op):
    path, edge, owner = _transition(config, op.transition)
    _free_name(config, op.name, owner, but=edge)
    line = f"Rename the transition {edge.function} to {op.name}"
    return op.model_copy(update={"transition": edge.id}), [_replace(f"{path}/function", op.name)], line


def _remove_transition(config, op):
    path, edge, owner = _transition(config, op.transition)
    line = f"Remove {edge.function}, from {owner.name if owner else 'any step'} to {edge.target}"
    return op.model_copy(update={"transition": edge.id}), [_remove(path)], line


def _set_guard(config, op):
    path, edge, _ = _transition(config, op.transition)
    patch = [_replace(f"{path}/description", op.text)]
    return op.model_copy(update={"transition": edge.id}), patch, f"Change when {edge.function} is taken"


def _set_fields(config, op):
    path, edge, _ = _transition(config, op.transition)
    patch = [_replace(f"{path}/properties", op.properties), _replace(f"{path}/required", op.required)]
    line = f"{edge.function} collects {', '.join(op.properties) or 'nothing'}"
    return op.model_copy(update={"transition": edge.id}), patch, line


def _set_requires(config, op):
    path, edge, _ = _transition(config, op.transition)
    line = (
        f"Allow {edge.function} only after {' and '.join(op.tools)} succeeded"
        if op.tools
        else f"Let {edge.function} be taken without a tool result"
    )
    return op.model_copy(update={"transition": edge.id}), [_replace(f"{path}/requires", op.tools)], line


def _retarget(config, op):
    path, edge, _ = _transition(config, op.transition)
    _, node = _step(config, op.target)
    done = op.model_copy(update={"transition": edge.id, "target": node.id})
    return (
        done,
        [_replace(f"{path}/target", node.name)],
        f"{edge.function} goes to {node.name} instead of {edge.target}",
    )


def _node_of(config: AgentConfig, step: NewStep) -> tuple[NewStep, dict]:
    if any(n.name == step.name for n in config.nodes):
        raise OpError(f"a step called '{step.name}' already exists.")
    step = step.model_copy(update={"id": step.id or _new_id("step_", step.name)})
    node = Node(id=step.id, name=step.name, tools=step.tools, end=step.end, meta=_meta(config, step.from_lines))
    return step, {**node.model_dump(mode="json"), "task_messages": _messages(step.instructions)}


def _free_name(config: AgentConfig, name: str, owner: Optional[Node], but: Optional[Edge] = None) -> None:
    """Refuses a transition's name that something else has where it is offered."""
    taken = {e.function for e in config.global_edges if e is not but} | RESERVED_FUNCTION_NAMES
    if owner is not None:
        taken |= {e.function for e in owner.edges if e is not but} | set(owner.tools)
    if name in taken:
        raise OpError(f"the name '{name}' is already used there. Pick another one.")


def _edge_of(config: AgentConfig, edge: NewTransition, owner: Optional[Node], target: str) -> tuple[Any, dict]:
    _free_name(config, edge.name, owner)
    edge = edge.model_copy(update={"id": edge.id or _new_id("tr_", owner.name if owner else None, edge.name)})
    doc = Edge(
        id=edge.id,
        function=edge.name,
        description=edge.guard,
        target=target,
        properties=edge.properties,
        required=edge.required,
        requires=edge.requires,
        meta=_meta(config, edge.from_lines),
    )
    return edge, doc.model_dump(mode="json")


def _add_step(config, op):
    op, node = _node_of(config, op)
    patch = [_add("/nodes/-", node)]
    if not config.nodes:
        patch.append(_replace("/initial_node", op.name))
    return op, patch, f"Add the step {op.name}{', which ends the call' if op.end else ''}"


def _add_transition(config, op):
    _, target = _step(config, op.target)
    i, owner = _step(config, op.step) if op.step is not None else (None, None)
    op, edge = _edge_of(config, op, owner, target.name)
    op = op.model_copy(update={"step": owner.id if owner else None, "target": target.id})
    path = "/global_edges/-" if owner is None else f"/nodes/{i}/edges/-"
    line = f"Add {op.name}, from {owner.name if owner else 'any step'} to {target.name}"
    return op, [_add(path, edge)], line + (f", only after {' and '.join(op.requires)} succeeded" if op.requires else "")


def _insert_step(config, op):
    path, edge, _ = _transition(config, op.transition)
    step, node = _node_of(config, op.step)
    onward, doc = _edge_of(config, op.onward, Node.model_validate(node), edge.target)
    node["edges"] = [doc]
    patch = [_add("/nodes/-", node), _replace(f"{path}/target", step.name)]
    line = f"Put the step {step.name} between {edge.function} and {edge.target}"
    if onward.requires:
        line += f", left only after {' and '.join(onward.requires)} succeeded"
    return op.model_copy(update={"transition": edge.id, "step": step, "onward": onward}), patch, line


def _rule_at(config: AgentConfig, ref: str) -> tuple[str, Rule]:
    """(path in the document, the rule)."""
    for i, line in enumerate(config.guidelines):
        for j, rule in enumerate(line.checks):
            if rule.id == ref:
                return f"/guidelines/{i}/checks/{j}", rule
    raise OpError(f"there is no rule '{ref}'.")


def _add_guideline(config, op):
    op = op.model_copy(update={"id": op.id or _new_id("gl_", op.text)})
    line = Guideline(id=op.id, text=op.text).model_dump(mode="json")
    return op, [_add("/guidelines/-", line)], f"Add the guideline: {op.text}"


def _set_guideline(config, op):
    i, _ = _line_of(config.guidelines, op.guideline, "guideline")
    return op, [_replace(f"/guidelines/{i}/text", op.text)], f"Change the guideline to: {op.text}"


def _reword_guideline(config, op):
    i, line = _line_of(config.guidelines, op.guideline, "guideline")
    meta = {k: v for k, v in line.meta.items() if k != "reworded_from"}
    was = line.meta.get("reworded_from", line.text)
    if line.checks and not op.fits and was != op.text:
        meta["reworded_from"] = was
    patch = [_replace(f"/guidelines/{i}/text", op.text), _replace(f"/guidelines/{i}/meta", meta)]
    return op, patch, f"Change the guideline to: {op.text}"


def _remove_guideline(config, op):
    i, line = _line_of(config.guidelines, op.guideline, "guideline")
    checks = f", and its {len(line.checks)} check{'s' if len(line.checks) > 1 else ''}" if line.checks else ""
    return op, [_remove(f"/guidelines/{i}")], f"Remove the guideline: {line.text}{checks}"


def _checks_of(config: AgentConfig, rule: Rule) -> str:
    """Where a rule goes: under the line it comes from."""
    if rule.guideline_id is None:
        raise OpError("a rule needs the guideline_id of the line it comes from.")
    i, _ = _line_of(config.guidelines, rule.guideline_id, "guideline")
    return f"/guidelines/{i}/checks/-"


def with_ids(config: AgentConfig, rule: Rule) -> Rule:
    """The rule with every step and transition by id. What can't be found stays as it is: lint reports it."""

    def atom(a):
        try:
            if a.kind == "step":
                return a.model_copy(update={"ref": _step(config, a.ref)[1].id})
            if a.kind == "transition":
                return a.model_copy(update={"ref": _transition(config, a.ref)[1].id})
        except OpError:
            pass
        return a

    names = {n.name: n.id for n in config.nodes}
    return rule.model_copy(
        update={
            **{side: [atom(a) for a in getattr(rule, side)] for side in ("a", "b", "when")},
            "good_endings": [names.get(e, e) for e in rule.good_endings],
        }
    )


def _checks_settled(config: AgentConfig, path: str) -> list[dict]:
    """A line reworded by hand asks whether its checks still fit (`meta.reworded_from`). Changing them answers that."""
    i = path.split("/")[2]
    return [_remove(f"/guidelines/{i}/meta/reworded_from")] if "reworded_from" in config.guidelines[int(i)].meta else []


def _add_rule(config, op):
    end = _checks_of(config, op.rule)
    rule = with_ids(config, op.rule).model_copy(update={"id": op.rule.id or _new_id("rule_", op.rule.text)})
    if any(r.id == rule.id for r in config.rules):
        raise OpError(f"a rule with the id '{rule.id}' already exists. Leave the id out for a new one.")
    patch = [_add(end, rule.model_dump(mode="json")), *_checks_settled(config, end)]
    return op.model_copy(update={"rule": rule}), patch, f"Add the rule: {rule.text}"


def _set_rule(config, op):
    end = _checks_of(config, op.rule)
    op = op.model_copy(update={"rule": with_ids(config, op.rule)})
    path, old = _rule_at(config, op.rule.id)
    doc = op.rule.model_dump(mode="json")
    same_line = old.guideline_id == op.rule.guideline_id
    patch = [_replace(path, doc)] if same_line else [_remove(path), _add(end, doc)]
    patch += _checks_settled(config, end)
    return op, patch, f"Change the rule to: {op.rule.text}"


def _remove_rule(config, op):
    path, rule = _rule_at(config, op.rule)
    return op, [_remove(path), *_checks_settled(config, path)], f"Remove the rule: {rule.text}"


_COMPILE = {
    SetName: _set_name,
    AddInput: _add_input,
    SetPersona: _set_persona,
    SetStart: _set_start,
    SetInstructions: _set_instructions,
    SetTools: _set_tools,
    SetGuard: _set_guard,
    SetFields: _set_fields,
    SetRequires: _set_requires,
    RetargetTransition: _retarget,
    AddStep: _add_step,
    AddTransition: _add_transition,
    InsertStep: _insert_step,
    RenameStep: _rename_step,
    RemoveStep: _remove_step,
    SetStepPersona: _set_step_persona,
    SetStepEnd: _set_step_end,
    SetStepActions: _set_step_actions,
    RenameTransition: _rename_transition,
    RemoveTransition: _remove_transition,
    SetVoice: _set_voice,
    SetModel: _set_model,
    SetInput: _set_input,
    RemoveInput: _remove_input,
    AddGuideline: _add_guideline,
    SetGuideline: _set_guideline,
    RewordGuideline: _reword_guideline,
    RemoveGuideline: _remove_guideline,
    AddRule: _add_rule,
    SetRule: _set_rule,
    RemoveRule: _remove_rule,
}
