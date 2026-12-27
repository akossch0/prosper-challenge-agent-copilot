#
# What changed between two agents, item by item: to find where the user's edits and a proposal meet,
# and to tell the copilot what the user did.
#
#   mine = touched(frozen, draft)            # {("step", "step_1", "task_messages"): Touch, ...}
#   theirs = touched(base, proposed)
#   meet(mine, theirs)                       # the items both changed, as a proposal's `clashes`
#   in_words(frozen, draft)                  # ["You changed the instructions of pick_slot. Now: ..."]
#
# Two edits meet when they change the same field of the same item, or when one of them adds or
# removes the item the other one changes. The same field set to the same value is no clash.
#

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from agent_builder.diff import diff
from agent_builder.edit_rows import AGENT_WORDS, FIELD_WORDS
from agent_builder.schema import AgentConfig

WHOLE = "*"  # the item was added or removed

Key = tuple[str, str, str]  # (kind, id, field)

# Two names of one thing: both are "what the transition collects".
SAME_FIELD = {"required": "properties"}


@dataclass
class Touch:
    kind: str  # step | transition | agent | input | rule | guideline
    id: str
    name: str
    field: str
    change: str  # added | removed | changed
    value: Any = None  # after the change


def touched(a: dict, b: dict) -> dict[Key, Touch]:
    """Everything that differs from agent `a` to agent `b`. Layout and notes (`meta`) don't count."""
    d = diff(a, b)
    after = AgentConfig.from_dict(b)
    steps = {n.id: n.model_dump(mode="json") for n in after.nodes}
    edges = {e.id: e.model_dump(mode="json") for e in [*(e for n in after.nodes for e in n.edges), *after.global_edges]}
    rules = {r.id: r.model_dump(mode="json") for r in after.rules}
    targets = {n.name: n.id for n in after.nodes}
    out: dict[Key, Touch] = {}

    def add(kind: str, id_: str, name: str, field: str, change: str, value: Any = None) -> None:
        if field != "meta":
            out[(kind, id_, SAME_FIELD.get(field, field))] = Touch(kind, id_, name, field, change, value)

    for field, change in d["agent"].items():
        value = targets.get(change["to"]) if field == "initial_node" else change["to"]
        add("agent", "agent", AGENT_WORDS.get(field, field), field, "changed", value)
    for change in ("added", "removed"):
        for s in d["steps"][change]:
            add("step", s["id"], s["name"], WHOLE, change)
        for group in ("transitions", "globals"):
            for t in d[group][change]:
                add("transition", t["id"], t["function"], WHOLE, change)
        for group, kind in (("guidelines", "guideline"), ("rules", "rule")):
            for line in d[group][change]:
                add(kind, line["id"], line["text"], WHOLE, change)
    inputs = {i.name: i.model_dump(mode="json") for i in after.inputs}
    before = {i.name: i.model_dump(mode="json") for i in AgentConfig.from_dict(a).inputs}
    for change in ("added", "removed"):
        for name in d["inputs"][change]:
            add("input", name, name, WHOLE, change)
    for name in d["inputs"]["changed"]:
        for field in ("label", "description", "required"):
            if inputs[name][field] != before[name][field]:
                add("input", name, name, field, "changed", inputs[name][field])
    for s in d["steps"]["renamed"]:
        add("step", s["id"], s["to"], "name", "changed", s["to"])
    for s in d["steps"]["changed"]:
        for field in s["fields"]:
            add("step", s["id"], s["name"], field, "changed", steps[s["id"]][field])
    for group in ("transitions", "globals"):
        for t in d[group]["changed"]:
            edge = edges[t["id"]]
            for field in t["fields"]:
                value = {
                    "target": targets.get(edge["target"]),
                    "step": t.get("step"),
                    "properties": [edge["properties"], edge["required"]],
                    "required": [edge["properties"], edge["required"]],
                }.get(field, edge.get(field))
                add("transition", t["id"], t["function"], field, "changed", value)
    for group, kind in (("guidelines", "guideline"), ("rules", "rule")):
        for line in d[group]["changed"]:
            value = rules[line["id"]] if kind == "rule" else line["text"]
            add(kind, line["id"], line["text"], "text", "changed", value)
    return out


def meet(mine: dict[Key, Touch], theirs: dict[Key, Touch], say: str = "You also changed {what}.") -> list[dict]:
    """The user's edits (`mine`) that a change (`theirs`) runs into, one entry per item and field."""
    out = []
    items = {(k, i) for k, i, _ in theirs}
    for (kind, id_, field), edit in mine.items():
        if (kind, id_) not in items:
            continue
        both = theirs.get((kind, id_, field))
        whole = theirs.get((kind, id_, WHOLE))
        if both is None and whole is None and field != WHOLE:
            continue  # the same item, another part of it
        if both is not None and field != WHOLE and _same(both.value, edit.value):
            continue
        text = "You removed {what}." if edit.change == "removed" else say
        out.append(
            {
                "kind": edit.kind,
                "id": edit.id,
                "name": edit.name,
                "field": None if edit.field == WHOLE else edit.field,
                "text": text.format(what=_what(edit)),
            }
        )
    return out


def _what(edit: Touch) -> str:
    if edit.kind == "agent":
        return edit.name
    if edit.field == WHOLE:
        return f"the {edit.kind} {edit.name}"
    if edit.kind == "transition" and edit.field == "target":
        return f"where {edit.name} goes"
    if edit.kind == "input":
        return f"the input {edit.name}"
    return f"{FIELD_WORDS.get(edit.field, edit.field + ' of')} {edit.name}"


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def in_words(a: dict, b: dict) -> list[str]:
    """The user's edits as sentences, with what each thing is now."""
    after = AgentConfig.from_dict(b)
    names = {n.id: n.name for n in after.nodes}
    lines = []
    for edit in touched(a, b).values():
        verb = {"added": "added", "removed": "removed", "changed": "changed"}[edit.change]
        lines.append(f"The user {verb} {_what(edit)}.{_now(edit, names)}")
    return lines


def _now(edit: Touch, names: dict[str, str]) -> str:
    value = edit.value
    if edit.change != "changed" or edit.kind in ("rule", "guideline"):
        return ""
    if edit.field == "task_messages":
        value = " ".join(m.get("content", "") for m in value)
    elif edit.field in ("target", "initial_node"):
        value = names.get(value or "", "a step that is gone")
    return f" Now: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"


def gone(line: Optional[str], reason: str = "") -> dict:
    """A clash for an op that cannot be applied at all: what it names is gone, or already there."""
    what = f"'{line}'" if line else "The check it was made with"
    why = "is already in your draft" if "already" in reason else "needs something that is gone from your draft"
    return {"kind": "agent", "id": "gone", "name": "", "field": None, "text": f"{what} {why}."}
