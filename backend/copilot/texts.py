#
# Calls, steps and agents as text for a model: the copilot, its subagents and the readers of test calls.
#
# Nothing here may show the mock calls' answer labels (CallTruth) or the caller's script they were generated from
# (Call.persona, Call.meta).
#

from __future__ import annotations

import json
from typing import Any, Optional

from agent_builder.schema import AgentConfig, Node
from app.models import Call
from mocks.tools import tool_succeeded


def ending(call: Call) -> str:
    words = {"completed": "ended in", "hung_up": "hung up in", "max_turns": "ran out of turns in", "error": "broke in"}
    return f"{words.get(call.outcome or '', 'still going in')} {call.end_step}"


def caller_name(call: Call) -> Optional[str]:
    """Who the call was with or about, when it is known."""
    named = [(call.collected, "full_name"), (call.collected, "patient_name")]
    named += [(call.inputs, "patient_name"), (call.inputs, "full_name")]
    return next((v.strip() for d, k in named if isinstance(v := (d or {}).get(k), str) and v.strip()), None)


def worked(events: list[dict]) -> set[str]:
    return {e["tool"] for e in events if e["type"] == "prosper.tool_result" and tool_succeeded(e["tool"], e["result"])}


def call_line(call: Call, t: dict) -> str:
    tools = sorted(worked(t["events"]))
    path = " > ".join(t["path"])
    return f"{call.id}: {ending(call)}. {path}. Tools that succeeded: {', '.join(tools) or 'none'}"


def call_text(call: Call, t: dict) -> str:
    version = f"version {call.version_number}" if call.version_number else "an unsaved change"
    return f"{call.id}, on {version}, {transcript(call, t)}"


def transcript(call: Call, t: dict) -> str:
    """The call without its id, or whether it was made on a version. Each line starts with its event's `seq`."""
    lines = [f"{ending(call)}, {round(call.duration_s or 0)} seconds."]
    if call.inputs:
        lines.append(f"Known before the call: {_short(call.inputs)}")
    for e in t["events"]:
        line = _event_text(e)
        if line:
            lines.append(f"{e['seq']} {line}")
    return "\n".join(lines)


def _event_text(e: dict) -> Optional[str]:
    kind = e["type"].removeprefix("prosper.")
    if kind == "turn":
        return f"{e['role']}: {e['text']}"
    if kind == "step_entered":
        return f"== {e['step']} =="
    if kind == "transition":
        fields = f" with {_short(e['fields'])}" if e.get("fields") else ""
        return f"takes {e['function']}{' (global)' if e.get('global') else ''}{fields}"
    if kind == "transition_refused":
        why = f"needs {', '.join(e['missing'])} to succeed first" if e.get("missing") else "nobody answered yet"
        return f"is refused {e['function']}: {why}"
    if kind == "tool_call":
        return f"runs {e['tool']} {_short(e['args'])}"
    if kind == "tool_result":
        how = "succeeded" if tool_succeeded(e["tool"], e["result"]) else "did NOT succeed"
        return f"{e['tool']} {how}: {_short(e['result'])}"
    if kind == "side_effect":
        return f"in the records: {e['kind']} {e.get('appointment_id', '')}".rstrip()
    if kind == "error":
        return f"error: {e.get('message')}"
    return None


def _short(value: Any, limit: int = 600) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "..."


def ways_out(node: Node) -> str:
    if node.end:
        return "Ends the call"
    return f"{len(node.edges)} way{'' if len(node.edges) == 1 else 's'} out"


def step_text(node: Node) -> str:
    lines = [f"{node.name} [{node.id}]{', ends the call' if node.end else ''}"]
    lines += ["Instructions:", *(m.content for m in node.task_messages)]
    if node.role_message:
        lines.append(f"Its own persona: {node.role_message}")
    if node.tools:
        lines.append(f"Tools: {', '.join(node.tools)}")
    for when, actions in (("Before", node.pre_actions), ("After", node.post_actions)):
        for action in actions:
            does = f"always says: {action['text']}" if action.get("text") else action.get("type")
            lines.append(f"{when} its first answer: {does}")
    for e in node.edges:
        lines.append(f"-> {e.function} [{e.id}] to {e.target}. When: {e.description}")
        for name, schema in e.properties.items():
            needed = "required" if name in e.required else "optional"
            lines.append(f"   collects {name} ({schema.get('type', 'any')}, {needed}): {schema.get('description', '')}")
        if e.requires:
            lines.append(f"   requires {' and '.join(e.requires)}")
    return "\n".join(lines)


def agent_text(config: AgentConfig) -> str:
    """All of an agent that decides what it does."""
    lines = "\n".join(f"- {g.text}" for g in config.guidelines)
    steps = [step_text(n) for n in config.nodes]
    return "\n\n".join([f"THE AGENT\n{config.persona}", f"GUIDELINES\n{lines}", "STEPS", *steps])
