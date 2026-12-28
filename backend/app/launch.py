#
# Launch: turn a start request body {agent_id, version?, inputs?, record_id?} into what
# a call needs (the version's config and the resolved inputs), or a LaunchError with a
# code the UI can show. Used by bot.py; the harness can use it too.
#
#   record_id  -> that record's `fields` become the inputs
#   inputs     -> explicit values override the record's
#   version    -> omitted means the latest version
#
# A call can also run on an agent that is no saved version (a proposal, the draft): pass `config`
# to resolve_launch or prepare_call. Its call row has version_number null and meta.config_hash.
# A start body with `proposal_id` does the same with a proposed change, and one with `draft: true` with
# the draft as it is. A call on the draft is a test call like any other: meta.on_draft puts it in the lists.
#
# Compilation (validation errors, missing required inputs) happens after this, in
# AgentBuilder; bot.py maps those exceptions onto the same error message shape.
#

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from agent_builder.schema import AgentConfig
from mocks.dataset import get_record

from . import store
from .db import session_scope
from .models import Proposal


class LaunchError(Exception):
    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


@dataclass
class Launch:
    agent_id: str
    version_number: Optional[int]  # None: an unsaved config
    config: AgentConfig
    inputs: dict[str, Any] = field(default_factory=dict)
    record_id: Optional[str] = None


def resolve_launch(body: Any, config: Optional[AgentConfig] = None) -> Launch:
    if not isinstance(body, dict) or not body.get("agent_id"):
        raise LaunchError("bad_request", "The start request has no agent_id.")
    agent_id = str(body["agent_id"])
    version = body.get("version")
    inputs = body.get("inputs")
    if inputs is None:
        inputs = {}
    record_id = body.get("record_id")
    if not isinstance(body.get("draft") or False, bool):
        raise LaunchError("bad_request", "draft must be true or false.")
    if not isinstance(inputs, dict):
        raise LaunchError("bad_request", "inputs must be an object.")
    if record_id is not None and not isinstance(record_id, str):
        raise LaunchError("bad_request", "record_id must be a string.")

    with session_scope() as s:
        try:
            store.get_agent(s, agent_id)
        except store.NotFound:
            raise LaunchError("unknown_agent", f"Agent {agent_id} does not exist.") from None
        if config is None and body.get("draft"):
            config = AgentConfig.from_dict(store.get_draft(s, agent_id).config)
        if config is not None:
            number = None
        elif version is None:
            v = store.latest_version(s, agent_id)
            if v is None:
                raise LaunchError("no_version", "This agent has no saved version yet. Save a version first.")
        else:
            try:
                if isinstance(version, bool) or (isinstance(version, float) and not version.is_integer()):
                    raise ValueError(version)
                v = store.get_version(s, agent_id, int(version))
            except (store.NotFound, ValueError, TypeError, OverflowError):
                raise LaunchError("unknown_version", f"Agent {agent_id} has no version {version}.") from None
        if config is None:
            number, config = v.number, AgentConfig.from_dict(v.config)

    resolved: dict[str, Any] = {}
    if record_id:
        record = get_record(str(record_id))
        if record is None:
            raise LaunchError("unknown_record", f"Record {record_id} does not exist.")
        resolved.update(record["fields"])
    resolved.update({k: v for k, v in inputs.items() if v is not None})
    # Keep only what the agent declares (a record carries fields for every baseline).
    declared = {i.name for i in config.inputs}
    resolved = {k: v for k, v in resolved.items() if k in declared}
    return Launch(
        agent_id=agent_id,
        version_number=number,
        config=config,
        inputs=resolved,
        record_id=str(record_id) if record_id else None,
    )


def _proposed(body: dict) -> AgentConfig:
    from copilot import proposals

    with session_scope() as s:
        row = s.get(Proposal, str(body["proposal_id"]))
        if row is None or row.agent_id != body.get("agent_id"):
            raise LaunchError("unknown_proposal", f"Proposal {body['proposal_id']} does not exist for this agent.")
        # On the draft as it is now, which is how the user sees it.
        config = proposals.fit(s, row).config
        if config is None:
            raise LaunchError("clash", "This change no longer fits the draft. Redo it first.")
        return AgentConfig.from_dict(config)


# ---- compile a launch into a runnable call --------------------------------------------


@dataclass
class PreparedCall:
    """A compiled agent plus its (not yet started) recorder."""

    config: AgentConfig  # as authored; resolved values live in the compiled nodes
    compiled: Any  # agent_builder.CompiledAgent
    recorder: Any  # app.recorder.CallRecorder


def prepare_call(
    body: Any,
    *,
    emitter: Any = None,
    source: str = "test",
    config: Optional[AgentConfig] = None,
    fallback_config: Optional[AgentConfig] = None,
    scenario_id: Optional[str] = None,
    meta: Optional[dict] = None,
    dataset: Optional[dict] = None,
) -> PreparedCall:
    """Resolve and compile a start body. Raises LaunchError for every refusal.

    With no agent_id and a fallback_config (bot.py passes example_flow.json), the
    fallback runs unrecorded: events are still emitted, nothing is written.
    `config` runs that agent instead of a saved version (see the top of this file).
    `meta` is merged into Call.meta (e.g. {"mode": "voice"} or {"mode": "text"}).
    `dataset` replaces today's mock records (a call that takes place on another day).
    """
    from agent_builder.builder import AgentBuilder, AgentValidationError
    from agent_builder.inputs import MissingInputError

    from .recorder import CallRecorder, end_steps_of

    extra_meta = dict(meta or {})
    if fallback_config is not None and not (isinstance(body, dict) and body.get("agent_id")):
        config, inputs, persist = fallback_config, {}, False
        agent_id, number, meta = None, None, {"fallback": True}
    else:
        if config is None and isinstance(body, dict) and body.get("proposal_id"):
            config = _proposed(body)
            extra_meta["proposal_id"] = body["proposal_id"]
        elif config is None and isinstance(body, dict) and body.get("draft"):
            extra_meta["on_draft"] = True
        launch = resolve_launch(body, config)
        config, inputs, persist = launch.config, launch.inputs, True
        agent_id, number = launch.agent_id, launch.version_number
        meta = {"record_id": launch.record_id} if launch.record_id else {}
    meta = {**meta, **extra_meta}

    recorder = CallRecorder(
        agent_id=agent_id,
        version_number=number,
        source=source,
        inputs=inputs,
        model=config.model,
        scenario_id=scenario_id,
        meta=meta,
        end_steps=end_steps_of(config),
        emitter=emitter,
        persist=persist,
    )
    try:
        compiled = AgentBuilder(config, inputs=inputs, hooks=recorder, dataset=dataset).compile()
    except AgentValidationError as e:
        raise LaunchError(
            "invalid_agent",
            "This version has errors, so it cannot run: "
            + "; ".join(p.message for p in e.problems if p.severity == "error"),
            problems=[p.model_dump() for p in e.problems],
        ) from None
    except MissingInputError as e:
        raise LaunchError("missing_inputs", str(e), missing=list(e.missing)) from None
    if persist and number is None:
        with session_scope() as s:
            recorder.meta["config_hash"] = store.save_snapshot(s, config)
    return PreparedCall(config=config, compiled=compiled, recorder=recorder)
