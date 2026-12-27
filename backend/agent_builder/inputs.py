#
# Call inputs: `{{name}}` placeholders in the persona, a step's role_message and
# its task message contents. Scanning feeds validation (`undeclared_input`);
# substitution runs before compiling, so the LLM never sees a raw placeholder.
#

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Optional

from .schema import AgentConfig

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")

# What an optional input that the call did not supply reads as.
NOT_PROVIDED = "(not provided)"


class MissingInputError(ValueError):
    """A required call input has no value. Raised before the call starts."""

    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("Missing required call input" + ("s" if len(missing) > 1 else "") + ": " + ", ".join(missing))


def find_placeholders(text: Optional[str]) -> list[str]:
    """Placeholder names in text, in order of first appearance, without duplicates."""
    if not text:
        return []
    seen: dict[str, None] = {}
    for m in PLACEHOLDER_RE.finditer(text):
        seen.setdefault(m.group(1), None)
    return list(seen)


def iter_text_fields(config: AgentConfig) -> Iterator[tuple[Optional[str], str, str]]:
    """Yield (step name or None for the persona, field label, text) for every templated field."""
    yield None, "persona", config.persona or ""
    for node in config.nodes:
        if node.role_message:
            yield node.name, "role_message", node.role_message
        for i, msg in enumerate(node.task_messages):
            yield node.name, f"task_messages[{i}]", msg.content or ""


def substitute(text: Optional[str], values: Mapping[str, str]) -> Optional[str]:
    """Replace every `{{name}}` with values[name]. Unknown names are left for validation to flag."""
    if text is None:
        return None

    def repl(m: re.Match) -> str:
        name = m.group(1)
        return str(values[name]) if name in values else m.group(0)

    return PLACEHOLDER_RE.sub(repl, text)


def resolve_input_values(config: AgentConfig, inputs: Optional[Mapping[str, object]]) -> dict[str, str]:
    """Values for every declared input. Raises MissingInputError for a missing required one.

    Empty strings count as missing. Optional inputs without a value read as NOT_PROVIDED.
    Values for undeclared names are ignored.
    """
    inputs = inputs or {}
    values: dict[str, str] = {}
    missing: list[str] = []
    for decl in config.inputs:
        raw = inputs.get(decl.name)
        value = "" if raw is None else str(raw).strip()
        if value:
            values[decl.name] = value
        elif decl.required:
            missing.append(decl.name)
        else:
            values[decl.name] = NOT_PROVIDED
    if missing:
        raise MissingInputError(missing)
    return values


def apply_inputs(config: AgentConfig, inputs: Optional[Mapping[str, object]]) -> AgentConfig:
    """Return a copy of config with every declared placeholder replaced by its call value."""
    values = resolve_input_values(config, inputs)
    resolved = config.model_copy(deep=True)
    resolved.persona = substitute(resolved.persona, values) or ""
    for node in resolved.nodes:
        node.role_message = substitute(node.role_message, values)
        for msg in node.task_messages:
            msg.content = substitute(msg.content, values) or ""
    return resolved
