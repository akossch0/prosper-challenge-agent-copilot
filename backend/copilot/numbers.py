#
# Background numbers about the stored production calls, for the copilot when it looks into something:
# where callers hang up, where calls come back, where they get stuck, what is left after a failed tool.
# They are counts, not findings: any of them can be just how this clinic works.
#

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median

from agent_builder.schema import AgentConfig
from mocks.tools import tool_succeeded

from .broken import Case

SHOWN = 8  # call ids per number


@dataclass
class _Stay:
    """One stay in a step."""

    call_id: str
    step: str
    agent_lines: int = 0
    last_failed: str | None = None  # the tool that ran last here, if it failed
    left: bool = False


def _stays(case: Case) -> list[_Stay]:
    out: list[_Stay] = []
    for e in case.events:
        kind = e["type"].removeprefix("prosper.")
        if kind == "step_entered":
            out.append(_Stay(case.id, e["step"]))
        elif out and kind == "turn" and e["role"] == "agent":
            out[-1].agent_lines += 1
        elif out and kind == "tool_result":
            out[-1].last_failed = None if tool_succeeded(e["tool"], e["result"]) else e["tool"]
        elif out and kind == "transition":
            out[-1].left = True
    return out


def in_words(cases: list[Case], config: AgentConfig, step: str | None = None) -> str:
    """Per step, or for one step with the calls."""
    by_step: dict[str, list[_Stay]] = defaultdict(list)
    entered: dict[str, Counter] = defaultdict(Counter)
    for case in cases:
        for stay in _stays(case):
            by_step[stay.step].append(stay)
            entered[stay.step][case.id] += 1
    lines = [f"{len(cases)} stored calls. These are counts, not problems."]
    for node in config.nodes:
        stays = by_step.get(node.name)
        if not stays or step not in (None, node.name, node.id):
            continue
        reached = len(entered[node.name])
        gone = [c.id for c in cases if c.outcome == "hung_up" and c.end_step == node.name]
        back = [i for i, n in entered[node.name].items() if n > 1]
        failed = [s.call_id for s in stays if s.left and s.last_failed]
        usual = median(s.agent_lines for s in stays)
        most = max(stays, key=lambda s: s.agent_lines)
        lines.append(f"{node.name}: {reached} calls reached it")
        for what, calls in (
            ("hung up here", gone),
            (f"came here more than once, up to {max(entered[node.name].values())} times", back),
            ("left it right after a tool had failed", failed),
        ):
            if calls:
                some = dict.fromkeys(calls)
                names = f": {', '.join(list(some)[:SHOWN])}" if step else ""
                lines.append(f"  {len(some)} {what}{names}")
        lines.append(f"  the agent speaks {usual:g} times in a stay, at most {most.agent_lines} ({most.call_id})")
    return "\n".join(lines)
