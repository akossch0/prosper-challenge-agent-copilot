#
# Stable ids for steps and transitions.
#
# Identity does not depend on a name: a step keeps its id through a rename, and a
# transition keeps its id through a retarget. Transitions still TARGET steps by name
# (Flows and the UI use names); the id is identity only.
#
# `assign_ids` fills in missing ids and never touches an id that is already set, so it
# is idempotent. A missing id is derived from the owner and the name, not drawn at random:
#
#   step        -> "step_" + 8 hex of sha1(step name)
#   transition  -> "tr_"   + 8 hex of sha1(owner step name or "*", function, occurrence)
#   guideline   -> "gl_"   + 8 hex of sha1(text)
#   rule        -> "rule_" + 8 hex of sha1(type, text)
#
# so loading the same id-less JSON twice (example_flow.json, a draft row without ids, a client
# that drops ids) gives the same ids, and version dedupe keeps working. If a derived id
# is already taken in the agent, a counter is mixed in until it is free. Explicit
# duplicates are left alone: validation reports them as `duplicate_id`.
#

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .schema import AgentConfig

STEP_PREFIX = "step_"
TRANSITION_PREFIX = "tr_"
GUIDELINE_PREFIX = "gl_"
RULE_PREFIX = "rule_"
GLOBAL_OWNER = "*"


def _derive(prefix: str, key: str, used: set[str]) -> str:
    salt = 0
    while True:
        material = key if salt == 0 else f"{key}\x00{salt}"
        candidate = prefix + hashlib.sha1(material.encode("utf-8")).hexdigest()[:8]
        if candidate not in used:
            used.add(candidate)
            return candidate
        salt += 1


def all_ids(config: AgentConfig) -> Iterable[str]:
    """Every id in document order (steps, their transitions, globals, guidelines, rules)."""
    for node in config.nodes:
        yield node.id
        for edge in node.edges:
            yield edge.id
    for edge in config.global_edges:
        yield edge.id
    for item in (*config.guidelines, *config.rules):
        yield item.id


def assign_ids(config: AgentConfig) -> AgentConfig:
    """Give everything in the agent that lacks an id a stable one. Mutates and returns `config`."""
    used = {i for i in all_ids(config) if i}
    for node in config.nodes:
        if not node.id:
            node.id = _derive(STEP_PREFIX, node.name, used)
    owners = [(node.name, node.edges) for node in config.nodes] + [(GLOBAL_OWNER, config.global_edges)]
    for owner, edges in owners:
        seen: dict[str, int] = {}
        for edge in edges:
            n = seen.get(edge.function, 0)
            seen[edge.function] = n + 1
            if not edge.id:
                edge.id = _derive(TRANSITION_PREFIX, f"{owner}\x00{edge.function}\x00{n}", used)
    for line in config.guidelines:
        if not line.id:
            line.id = _derive(GUIDELINE_PREFIX, line.text, used)
    for rule in config.rules:
        if not rule.id:
            rule.id = _derive(RULE_PREFIX, f"{rule.type}\x00{rule.text}", used)
    return config
