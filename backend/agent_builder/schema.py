#
# Agent schema: the declarative contract the editor, the API and the compiler share.
#
# Design rule: stay close to Pipecat Flows' own vocabulary. A step (node) carries
# Pipecat's native fields (`role_message`, `task_messages`, `pre/post_actions`)
# verbatim. What we add is data a UI can emit: `edges` (transitions with a string
# `target`), step-level `tools` (names from the mock tool set), top-level
# `global_edges` and declared call `inputs`.
#
# Pydantic checks SHAPE only. Meaning (targets exist, tools are known, names are
# valid) lives in `validation.py`, so a draft with a broken target can still be
# saved and shows a problem instead of failing to load.
#
# Unknown keys are ignored on load (Pydantic's default), never forbidden, so
# older JSON such as `backend/example_flow.json` keeps loading unchanged.
#
# Identity: steps and transitions carry a persisted string `id`.
# Loading JSON without ids assigns stable ones (`ids.assign_ids`) and keeps any id
# already present, so normalization is idempotent. Transitions still target steps by
# NAME; the id is identity only. The agent, each step and each transition also carry a
# free-form `meta` dict (provenance, copilot rationale) that the compiler ignores.
#

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ids import assign_ids

DEFAULT_VOICE_ID = (
    "XrExE9yKIg1WjnnlVkGX"  # ElevenLabs "Matilda", a premade voice (the free plan refuses library voices via the API)
)
DEFAULT_MODEL = "gpt-6.1-terra"

# What an agent can speak with and think with, each with a word on its character. The same lists as in the editor
# (frontend/src/defaults.ts). A document can hold another one: somebody imported it.
VOICES = {
    DEFAULT_VOICE_ID: ("Matilda", "warm"),
    "pNInz6obpgDQGcFmaJgB": ("Adam", "calm"),
    "EXAVITQu4vr4xnSDxMaL": ("Sarah", "reassuring"),
}
MODELS = {
    DEFAULT_MODEL: "the most reliable, the default",
    "gpt-6-luna": "answers about twice as fast, but takes a wrong turn more often",
}

INPUT_NAME_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*$"


class TaskMessage(BaseModel):
    """One Flows task message. Extra keys pass through to Pipecat untouched."""

    model_config = ConfigDict(extra="allow")

    role: str = "developer"
    content: str = ""


class Edge(BaseModel):
    """A transition out of a step, exposed to the LLM as a callable function."""

    id: str = Field(default="", description="Stable transition id. Assigned on load when missing.")
    function: str = Field(description="Function name the LLM calls to take this transition.")
    description: str = Field(default="", description="When the model should call it.")
    target: str = Field(description="Name of the step to move to.")
    properties: dict[str, Any] = Field(
        default_factory=dict, description="Fields to collect, as JSON-schema properties."
    )
    required: list[str] = Field(default_factory=list)
    requires: list[str] = Field(
        default_factory=list,
        description="Tools that must have succeeded in this step before the transition can be taken.",
    )
    meta: dict[str, Any] = Field(default_factory=dict, description="Free-form: provenance, rationale.")

    @classmethod
    def from_dict(cls, d: dict) -> Edge:
        return cls.model_validate(d)


class Node(BaseModel):
    """A single conversational step. Fields mirror Pipecat Flows' NodeConfig."""

    id: str = Field(default="", description="Stable step id. Assigned on load when missing.")
    name: str
    task_messages: list[TaskMessage] = Field(default_factory=list)
    role_message: Optional[str] = Field(default=None, description="Overrides the agent persona for this step.")
    edges: list[Edge] = Field(default_factory=list)
    pre_actions: list[dict[str, Any]] = Field(default_factory=list)
    post_actions: list[dict[str, Any]] = Field(default_factory=list)
    end: bool = Field(default=False, description="Terminal step: ends the call.")
    tools: list[str] = Field(default_factory=list, description="Mock tool names this step may call.")
    meta: dict[str, Any] = Field(default_factory=dict, description="Free-form: provenance, rationale.")

    @classmethod
    def from_dict(cls, d: dict) -> Node:
        return cls.model_validate(d)


class AgentInput(BaseModel):
    """A value supplied per call (for example from a dataset record), referenced as {{name}}."""

    name: str = Field(pattern=INPUT_NAME_PATTERN)
    label: str = ""
    description: Optional[str] = None
    required: bool = True


AtomKind = Literal["step", "transition", "tool_ok", "tool_failed", "tool_called", "side_effect", "field"]


class Atom(BaseModel):
    """One thing that can happen in a call. `ref` is a step or transition id, a tool name, a side effect
    kind or a field name, by `kind`."""

    kind: AtomKind
    ref: str


RuleType = Literal["before", "never_after", "max_retries", "leads_to", "always_reachable"]


class Rule(BaseModel):
    """A guideline line as something code can check (agent_builder/rules). `a`, `b` and `when` mean "any of".

    before            nothing in b happens until something in a has
    never_after       once something in a has happened, nothing in b does
    max_retries       things in a happen at most `max` times in a call
    leads_to          after the last a, something in b happens before the call ends (if `when` is set, only
                      in calls where something in `when` happens too)
    always_reachable  every step that doesn't end the call has a way to a step in a, without global transitions
    """

    id: str = Field(default="", description="Stable id. Assigned on load when missing.")
    guideline_id: Optional[str] = Field(
        default=None, description="The guideline line it comes from. In a document, always the line it is under."
    )
    text: str = Field(default="", description="The rule in plain words, as the clinic approves it.")
    type: RuleType
    a: list[Atom] = Field(default_factory=list)
    b: list[Atom] = Field(default_factory=list)
    when: list[Atom] = Field(default_factory=list)
    max: Optional[int] = None
    endings: Literal["any", "good"] = Field(
        default="any", description="leads_to: judge every call, or only those that end in one of good_endings."
    )
    good_endings: list[str] = Field(default_factory=list, description="Ids of end steps.")
    meta: dict[str, Any] = Field(default_factory=dict, description="Free-form: provenance, rationale.")


class Guideline(BaseModel):
    """One plain line of what the clinic wants, with the checks that code can make of it. Many lines have none."""

    id: str = Field(default="", description="Stable id. Assigned on load when missing.")
    text: str
    checks: list[Rule] = Field(default_factory=list, description="Rules that check this line.")
    meta: dict[str, Any] = Field(default_factory=dict, description="Free-form: provenance, rationale.")


Direction = Literal["incoming", "outgoing"]


class AgentConfig(BaseModel):
    """A complete agent: identity, persona and the conversation graph."""

    name: str
    direction: Direction = Field(
        default="incoming",
        description=(
            "Chosen once when the agent is made. incoming: people call in and it learns everything "
            "by asking. outgoing: it calls someone about one record, with `inputs` filled in before the call."
        ),
    )
    initial_node: str = Field(default="", description="Start step. Empty is allowed in a draft.")
    nodes: list[Node] = Field(default_factory=list)
    persona: str = Field(default="", description="Default role message for every step.")
    voice_id: str = DEFAULT_VOICE_ID
    model: str = DEFAULT_MODEL
    global_edges: list[Edge] = Field(default_factory=list, description="Transitions available from every step.")
    inputs: list[AgentInput] = Field(default_factory=list)
    guidelines: list[Guideline] = Field(default_factory=list, description="What the clinic wants, one line each.")
    meta: dict[str, Any] = Field(default_factory=dict, description="Free-form: provenance, rationale.")

    @model_validator(mode="after")
    def _normalize_ids(self) -> AgentConfig:
        assign_ids(self)
        for line in self.guidelines:
            for rule in line.checks:
                rule.guideline_id = line.id
        return self

    @property
    def rules(self) -> list[Rule]:
        """Every check, in the order of the lines they are under."""
        return [rule for line in self.guidelines for rule in line.checks]

    @classmethod
    def from_dict(cls, d: dict) -> AgentConfig:
        return cls.model_validate(d)

    def to_dict(self) -> dict:
        return self.model_dump(mode="json")

    def node(self, name: str) -> Optional[Node]:
        return next((n for n in self.nodes if n.name == name), None)

    def node_by_id(self, step_id: str) -> Optional[Node]:
        return next((n for n in self.nodes if n.id == step_id), None)


def voice_name(voice_id: str) -> str:
    return VOICES[voice_id][0] if voice_id in VOICES else voice_id


def agent_json_schema() -> dict:
    """JSON Schema of an agent document, for the frontend and the API."""
    return AgentConfig.model_json_schema()
