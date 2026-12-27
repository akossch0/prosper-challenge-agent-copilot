#
# The agent as a directed graph of step names: who leads to whom, and what a call can reach.
#
#   adj = successors(config)                       # {step: [targets]}, global transitions included
#   adj = successors(config, include_global=False) # the step's own transitions only
#   reachable(adj, "greeting")                     # {"greeting", ...}
#

from __future__ import annotations

from collections import deque

from .schema import AgentConfig


def successors(config: AgentConfig, *, include_global: bool = True) -> dict[str, list[str]]:
    """Each step's targets, in document order. Targets that are not steps are left out.

    Global transitions can be taken from any step, so they add their target to every step.
    """
    adj: dict[str, list[str]] = {n.name: [] for n in config.nodes}
    for node in config.nodes:  # two steps with the same name (an error, but a draft may hold it) share one entry
        adj[node.name].extend(e.target for e in node.edges if e.target in adj)
    if include_global:
        shared = [g.target for g in config.global_edges if g.target in adj]
        for targets in adj.values():
            targets.extend(shared)
    return adj


def reachable(adj: dict[str, list[str]], start: str) -> set[str]:
    """Every step a walk from `start` can enter, `start` included."""
    seen = {start}
    queue = deque([start])
    while queue:
        for target in adj.get(queue.popleft(), []):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen
