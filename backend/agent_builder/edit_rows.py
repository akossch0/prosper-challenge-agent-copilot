#
# What differs between two agents, as rows for people: a proposal's card, a version, the draft. diff.py says which
# fields differ, this says it with the values before and after.
#
#   edits = edit_rows(before, after)     # {"agent": [row], "guidelines": [row]}
#   count(edits)                         # how many
#   message_of(edits)                    # "Changed the instructions of Greeting, renamed Pick slot and 3 more edits"
#
# Agent rows are steps, transitions, settings and inputs in the order of the document, and the removed steps last. What
# only follows from another edit is no row: the transitions of a removed step, an arrow to a renamed step. Layout and
# `meta` never count.
#

from __future__ import annotations

import re
from typing import Any, Optional, Union

from .diff import _cfg, _global_edges, _same, _step_edges, _unique_key, diff
from .schema import AgentConfig, Edge, Node, voice_name

STEP_LABELS = {
    "task_messages": "Instructions",
    "role_message": "Its own persona",
    "tools": "Tools",
    "pre_actions": "Said first",
    "post_actions": "Said after",
    "end": "Ends the call",
}
TRANSITION_LABELS = {
    "step": "Leaves from",
    "description": "When to take it",
    "properties": "Collects",
    "required": "Must collect",
    "requires": "Only after",
}
SETTING_LABELS = {
    "name": "Name",
    "initial_node": "Start step",
    "persona": "Persona",
    "voice_id": "Voice",
    "model": "Model",
}
INPUT_LABELS = {"label": "Label", "description": "What it is", "required": "Required"}

# In a sentence: "the instructions of pick_slot".
FIELD_WORDS = {
    "task_messages": "the instructions of",
    "tools": "the tools of",
    "role_message": "the persona of",
    "pre_actions": "what is said before",
    "post_actions": "what is said after",
    "end": "whether the call ends in",
    "name": "the name of",
    "function": "the name of",
    "description": "when to take",
    "target": "where it goes for",
    "properties": "what is collected by",
    "required": "what is collected by",
    "requires": "the tools awaited by",
    "step": "the step of",
    "text": "the text of",
}
AGENT_WORDS = {
    "persona": "the persona",
    "initial_node": "the start step",
    "model": "the model",
    "voice_id": "the voice",
}

Agent = Union[AgentConfig, dict]


def edit_rows(before: Agent, after: Agent) -> dict[str, list[dict]]:
    a, b = _cfg(before), _cfg(after)
    return {"agent": _agent_rows(a, b), "guidelines": _guideline_rows(a, b)}


def count(edits: dict[str, list[dict]]) -> int:
    return len(edits["agent"]) + len(edits["guidelines"])


# ---- the agent -------------------------------------------------------------------------------


def _agent_rows(a: AgentConfig, b: AgentConfig) -> list[dict]:
    d = diff(a, b)
    old_steps, new_steps = _steps(a), _steps(b)
    changed = {s["id"]: s["fields"] for s in d["steps"]["changed"]}
    renamed = {s["id"]: s["from"] for s in d["steps"]["renamed"]}
    arrows = _transition_rows(a, b, d)

    def settings(*fields: str) -> list[dict]:
        return [_setting(f, d["agent"][f]) for f in fields if f in d["agent"]]

    out = settings("name", "initial_node")
    for id_, node in new_steps.items():
        old = old_steps.get(id_)
        fields = [_field(f, STEP_LABELS, *_step_values(f, old, node)) for f in changed.get(id_, []) if f in STEP_LABELS]
        if old is None:
            out.append(_row("step", "added", id_, node.name, fields=_new_step(node)))
        elif fields or id_ in renamed:
            out.append(_row("step", "changed", id_, node.name, renamed_from=renamed.get(id_), fields=fields))
        out += arrows.pop(id_, [])
    out += settings("persona", "voice_id", "model")
    out += arrows.pop(None, [])
    out += _input_rows(a, b, d["inputs"])
    return out + [_row("step", "removed", s["id"], s["name"]) for s in d["steps"]["removed"]]


def _row(kind: str, change: str, id_: str, name: str, **more: Any) -> dict:
    return {"kind": kind, "change": change, "id": id_, "name": name, "renamed_from": None, "fields": [], **more}


def _field(field: str, labels: dict[str, str], before: Any, after: Any) -> dict:
    return {"field": field, "label": labels[field], "before": before, "after": after}


def _setting(field: str, change: dict) -> dict:
    before, after = change["from"], change["to"]
    if field == "voice_id":
        before, after = voice_name(before), voice_name(after)
    elif field == "model":
        before, after = _model_name(before), _model_name(after)
    return {
        "kind": "setting",
        "change": "changed",
        "id": field,
        "label": SETTING_LABELS[field],
        "before": before,
        "after": after,
    }


def _model_name(id_: str) -> str:
    """As the settings show it: "GPT-6.1 Terra"."""
    number, _, name = id_.removeprefix("gpt-").partition("-")
    return f"GPT-{number} {name.capitalize()}".strip() if id_.startswith("gpt-") else id_


def _steps(config: AgentConfig) -> dict[str, Node]:
    seen: dict[str, int] = {}
    return {_unique_key(seen, n.id): n for n in config.nodes}


def _step_values(field: str, old: Node, new: Node) -> tuple[Any, Any]:
    if field == "task_messages":
        before, after = ("\n\n".join(m.content for m in n.task_messages) for n in (old, new))
        if before != after:
            return before, after
    dumped = (n.model_dump(mode="json")[field] for n in (old, new))
    return next(dumped), next(dumped)


def _new_step(node: Node) -> list[dict]:
    """What a new step tells the agent to do, and with which tools."""
    empty = Node(id=node.id, name=node.name)
    pairs = [(f, *_step_values(f, empty, node)) for f in ("task_messages", "tools")]
    return [_field(f, STEP_LABELS, old, new) for f, old, new in pairs if new]


def _transition_rows(a: AgentConfig, b: AgentConfig, d: dict) -> dict[Optional[str], list[dict]]:
    """By the step they leave from, None for those available everywhere."""
    old = {**_step_edges(a), **_global_edges(a)}
    new = {**_step_edges(b), **_global_edges(b)}
    kept = {n.id for n in b.nodes}
    changed = {t["id"]: t["fields"] for group in ("transitions", "globals") for t in d[group]["changed"]}
    out: dict[Optional[str], list[dict]] = {}

    def ends(config: AgentConfig, edge: Edge, owner: Optional[str]) -> dict:
        return {"from": _ref(config, owner, by_id=True), "to": _ref(config, edge.target)}

    for id_, (edge, _, owner) in new.items():
        before = old.get(id_)
        if before is None:
            row = _row("transition", "added", id_, edge.function, **ends(b, edge, owner))
        elif id_ in changed or (before[2] is None) != (owner is None):
            row = _changed_transition(a, b, id_, before, new[id_], changed.get(id_, []))
        else:
            continue
        if row is not None:
            out.setdefault(owner, []).append(row)
    for id_, (edge, _, owner) in old.items():
        if id_ not in new and (owner is None or owner in kept):
            out.setdefault(owner, []).append(_row("transition", "removed", id_, edge.function, **ends(a, edge, owner)))
    return out


def _changed_transition(
    a: AgentConfig, b: AgentConfig, id_: str, old: tuple, new: tuple, changed: list[str]
) -> Optional[dict]:
    (was, was_in, was_owner), (now, now_in, owner) = old, new
    da, db = was.model_dump(mode="json"), now.model_dump(mode="json")
    fields = [_field(f, TRANSITION_LABELS, da[f], db[f]) for f in changed if f in TRANSITION_LABELS and f in db]
    if was_owner != owner:
        fields.insert(0, _field("step", TRANSITION_LABELS, was_in, now_in))
    renamed = was.function if was.function != now.function else None
    row = _row("transition", "changed", id_, now.function, renamed_from=renamed, fields=fields)
    row |= {"from": _ref(b, owner, by_id=True), "to": _ref(b, now.target)}
    if "target" in changed:
        before = _ref(a, was.target)
        still = b.node_by_id(before["id"]) if before["id"] else None
        row["was_to"] = {**before, "name": still.name if still else before["name"], "removed": still is None}
    return row if fields or renamed or "target" in changed else None


def _ref(config: AgentConfig, step: Optional[str], *, by_id: bool = False) -> Optional[dict]:
    """A step as {id, name}. A target that is no step has only its name."""
    if step is None:
        return None
    node = config.node_by_id(step) if by_id else config.node(step)
    return {"id": node.id if node else None, "name": node.name if node else step}


def _input_rows(a: AgentConfig, b: AgentConfig, d: dict) -> list[dict]:
    old, new = ({i.name: i for i in c.inputs} for c in (a, b))
    out = []
    for name, one in new.items():
        if name in d["added"]:
            out.append(_row("input", "added", name, one.label or name))
        elif name in d["changed"]:
            pairs = [(f, getattr(old[name], f), getattr(one, f)) for f in INPUT_LABELS]
            fields = [_field(f, INPUT_LABELS, x, y) for f, x, y in pairs if x != y]
            out.append(_row("input", "changed", name, one.label or name, fields=fields))
    return out + [_row("input", "removed", name, old[name].label or name) for name in d["removed"]]


# ---- the guidelines ----------------------------------------------------------------------------


def _guideline_rows(a: AgentConfig, b: AgentConfig) -> list[dict]:
    old, new = ({g.id: (i, g) for i, g in enumerate(c.guidelines, start=1)} for c in (a, b))
    rows = []
    for id_ in dict.fromkeys([*old, *new]):
        number, was = old.get(id_, (None, None))
        place, now = new.get(id_, (None, None))
        checks = _check_rows(was.checks, now.checks) if was and now else []
        if was and now and was.text == now.text and not checks:
            continue
        rows.append(
            {
                "id": id_,
                "number": number or place,
                "change": "added" if was is None else "removed" if now is None else "changed",
                "before": was.text if was else None,
                "after": now.text if now else None,
                "checks": checks or (_check_rows([], now.checks) if was is None else []),
            }
        )
    return sorted(rows, key=lambda r: r["number"])


def _check_rows(a: list, b: list) -> list[dict]:
    old, new = ({r.id: r for r in checks} for checks in (a, b))

    def own(rule) -> dict:
        return rule.model_dump(mode="json", exclude={"meta"})

    rows = [
        {"id": i, "change": "changed" if i in old else "added", "text": r.text}
        for i, r in new.items()
        if i not in old or not _same(own(old[i]), own(r))
    ]
    return rows + [{"id": i, "change": "removed", "text": r.text} for i, r in old.items() if i not in new]


# ---- in a sentence -----------------------------------------------------------------------------


def message_of(edits: dict[str, list[dict]], first: int = 2) -> str:
    """What a version does, for one that nobody wrote a message for."""
    said = [_words(row) for row in edits["agent"]] + [_guideline_words(row) for row in edits["guidelines"]]
    if not said:
        return "Changed the layout"
    more = len(said) - first
    if more > 0:
        text = f"{', '.join(said[:first])} and {more} more edit{'s' if more > 1 else ''}"
    else:
        text = " and ".join(said)
    return text[0].upper() + text[1:]


def plain_name(name: str) -> str:
    """pick_slot as people read it in the app: Pick slot."""
    text = name.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def plain_names(text: str) -> str:
    """The same for every pick_slot in a text. Ids of calls stay as they are."""
    return re.sub(r"(?<![\w-])[a-z]+(?:_[a-z0-9]+)+(?![\w-])", lambda m: plain_name(m[0]), text)


def _words(row: dict) -> str:
    if row["kind"] == "setting":
        return f"changed {AGENT_WORDS.get(row['id'], 'the name')}"
    name = plain_name(row["name"])
    if row["change"] != "changed":
        return f"{row['change']} the {row['kind']} {name}"
    parts = [f["field"] for f in row["fields"]] + ["target"] * ("was_to" in row)
    if row["renamed_from"] and not parts:
        return f"renamed {plain_name(row['renamed_from'])}"
    if row["kind"] == "input" or row["renamed_from"] or len(parts) != 1:
        return f"changed {name}"
    if parts == ["target"]:
        return f"changed where {name} goes"
    return f"changed {FIELD_WORDS[parts[0]]} {name}"


def _guideline_words(row: dict) -> str:
    if row["change"] == "added":
        return "added a guideline"
    if row["change"] == "changed" and row["before"] == row["after"]:
        return f"changed the checks of guideline {row['number']}"
    return f"{row['change']} guideline {row['number']}"
