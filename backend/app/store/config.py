# Canonical configs, their problems, and the two errors the store raises.

from __future__ import annotations

import hashlib
import json

from sqlmodel import Session

from agent_builder.schema import AgentConfig
from agent_builder.validation import Problem, validate

from ..models import ConfigSnapshot


class InvalidAgent(ValueError):
    """The draft does not compile, so it cannot become a numbered version."""

    def __init__(self, problems: list[dict]):
        super().__init__("The draft has errors, so it was not saved as a version.")
        self.problems = problems


class NotFound(LookupError):
    """A requested row does not exist."""


def canonical(config: dict | AgentConfig) -> dict:
    """Parse (shape check, raises pydantic.ValidationError) and normalize a config."""
    if isinstance(config, AgentConfig):
        return config.to_dict()
    return AgentConfig.from_dict(config).to_dict()


def config_hash(config: dict | AgentConfig) -> str:
    """The same for two agents a call cannot tell apart: guidelines, rules and meta are left out."""

    def runtime(value):
        if isinstance(value, dict):
            return {k: runtime(v) for k, v in value.items() if k != "meta"}
        return [runtime(v) for v in value] if isinstance(value, list) else value

    doc = {k: v for k, v in canonical(config).items() if k not in ("guidelines", "rules")}
    return hashlib.sha256(json.dumps(runtime(doc), sort_keys=True).encode()).hexdigest()[:16]


def save_snapshot(session: Session, config: AgentConfig) -> str:
    """Keep a config calls run on although it is not a version. Returns its hash."""
    key = config_hash(config)
    if session.get(ConfigSnapshot, key) is None:
        session.add(ConfigSnapshot(hash=key, config=canonical(config)))
        session.flush()
    return key


def get_snapshot(session: Session, key: str) -> dict:
    row = session.get(ConfigSnapshot, key)
    if row is None:
        raise NotFound(f"config {key} not found")
    return row.config


def problems_for(config: dict) -> list[Problem]:
    return validate(AgentConfig.from_dict(config))


def problem_dicts(config: dict) -> list[dict]:
    return [p.model_dump() for p in problems_for(config)]
