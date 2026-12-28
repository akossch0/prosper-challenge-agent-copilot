# What a rule's atoms point at: which are gone, what a rule still lacks, and atoms in words.

from __future__ import annotations

from collections.abc import Iterable
from typing import Optional

from mocks.tools import SIDE_EFFECT_KINDS, TOOL_NAMES

from ..schema import AgentConfig, Atom, Rule

SIDE_EFFECT_WORDS = {
    "appointment_booked": "an appointment being booked",
    "appointment_cancelled": "an appointment being cancelled",
}


def exists(atom: Atom, config: AgentConfig) -> bool:
    """Whether the thing the atom names is in this agent (or, for tools and side effects, exists at all:
    a tool no step offers simply never succeeds, which is for the checks to find)."""
    if atom.kind == "step":
        return config.node_by_id(atom.ref) is not None
    if atom.kind == "transition":
        return any(e.id == atom.ref for e in _edges(config))
    if atom.kind == "field":
        return any(atom.ref in e.properties for e in _edges(config))
    if atom.kind == "side_effect":
        return atom.ref in SIDE_EFFECT_KINDS
    return atom.ref in TOOL_NAMES


def _edges(config: AgentConfig):
    for node in config.nodes:
        yield from node.edges
    yield from config.global_edges


def missing_refs(rule: Rule, config: AgentConfig) -> list[str]:
    """What the rule names that is gone, in words. Empty for a rule that can be checked."""
    gone = [f"the {a.kind.replace('_', ' ')} {a.ref}" for a in _all(rule) if not exists(a, config)]
    ends = {n.id for n in config.nodes if n.end}
    if rule.type == "leads_to" and rule.endings == "good":
        gone += [f"the end step {i}" for i in rule.good_endings if i not in ends]
    return list(dict.fromkeys(gone))


def _all(rule: Rule) -> Iterable[Atom]:
    """The atoms the rule's type uses."""
    yield from rule.a
    if rule.type in ("before", "never_after", "leads_to"):
        yield from rule.b
    if rule.type == "leads_to":
        yield from rule.when


def incomplete(rule: Rule) -> Optional[str]:
    """What a rule of this type still needs, as a sentence, or None."""
    if not rule.a:
        return "it does not say what it is about."
    if rule.type in ("before", "never_after", "leads_to") and not rule.b:
        return "it only says one of the two things it is about."
    if rule.type == "max_retries" and (rule.max is None or rule.max < 0):
        return "it has no limit."
    if rule.type == "leads_to" and rule.endings == "good" and not rule.good_endings:
        return "it does not say which endings are good."
    if rule.type == "always_reachable" and any(a.kind != "step" for a in rule.a):
        return "only a step can be always reachable."
    return None


def describe(atoms: list[Atom], config: AgentConfig) -> str:
    """ "taking slot_selected or book_appointment succeeding" """
    return " or ".join(_words(a, config) for a in atoms)


def applies_when(rule: Rule, config: AgentConfig) -> str:
    """What has to happen in a call before the rule says anything about it: "an appointment being cancelled"."""
    if rule.type == "always_reachable":
        return ""
    first = describe(rule.b if rule.type == "before" else rule.a, config)
    return f"{first} and {describe(rule.when, config)}" if rule.type == "leads_to" and rule.when else first


def _words(atom: Atom, config: AgentConfig) -> str:
    if atom.kind == "step":
        node = config.node_by_id(atom.ref)
        return f"entering {node.name if node else atom.ref}"
    if atom.kind == "transition":
        name = next((e.function for e in _edges(config) if e.id == atom.ref), atom.ref)
        return f"taking {name}"
    if atom.kind == "field":
        return f"collecting {atom.ref}"
    if atom.kind == "side_effect":
        return SIDE_EFFECT_WORDS.get(atom.ref, atom.ref)
    return {"tool_ok": f"{atom.ref} succeeding", "tool_failed": f"{atom.ref} failing"}.get(
        atom.kind, f"calling {atom.ref}"
    )


# ---- a broken rule in a few words ------------------------------------------------------------


def when_broken(rule: Rule, config: AgentConfig) -> str:
    """What went wrong in a call that broke the rule: "Appointment cancelled before one was booked". Of
    several things that would have done, it names the first."""

    def said(atoms: list[Atom], form: int) -> str:
        return _forms(atoms[0], config)[form]

    def then(first: list[Atom], second: list[Atom], form: int) -> str:
        """The second thing, after the first: "before one was booked" where both are about an appointment."""
        text = said(second, form)
        what = [a[0].ref.rpartition("_")[0] if a[0].kind == "side_effect" else "" for a in (first, second)]
        if not what[0] or what[0] != what[1]:
            return text
        return f"{'none' if form == 2 else 'one'} was {second[0].ref.rpartition('_')[2]}"

    if incomplete(rule):
        return rule.text
    if rule.type == "before":
        text = f"{said(rule.b, 0)} before {then(rule.b, rule.a, 1)}"
    elif rule.type == "never_after":
        text = f"{said(rule.b, 0)} after {then(rule.b, rule.a, 1)}"
    elif rule.type == "max_retries":
        text = f"{said(rule.a, 0)} more than {rule.max} {'time' if rule.max == 1 else 'times'}"
    elif rule.type == "leads_to":
        text = f"{said(rule.when or rule.a, 0)}, but {then(rule.when or rule.a, rule.b, 2)}"
    else:
        return rule.text
    return text if "_" in text.split()[0] else text[0].upper() + text[1:]  # a name stays as it is


DOES = {"tool_ok": "succeeds", "tool_failed": "fails"}


def drawn(rule: Rule, config: AgentConfig) -> dict[str, list[dict[str, str]]]:
    """The things a rule is about, for a picture of the path it asks for: what kind of thing each is, its name, and
    what it does where that matters."""

    def one(a: Atom) -> dict[str, str]:
        if a.kind.startswith("tool"):
            return {"kind": "tool", "name": a.ref, "does": DOES.get(a.kind, "")}
        if a.kind == "step":
            node = config.node_by_id(a.ref)
            return {"kind": "step", "name": node.name if node else a.ref, "does": ""}
        return {"kind": a.kind if a.kind == "transition" else "other", "name": _forms(a, config)[0], "does": ""}

    return {side: [one(a) for a in getattr(rule, side)] for side in ("a", "b", "when")}


def _forms(atom: Atom, config: AgentConfig) -> tuple[str, str, str]:
    """Said by itself, inside a sentence, and when it never happened. Names stay as the document writes them."""
    if atom.kind == "side_effect":
        what, _, done = atom.ref.rpartition("_")  # appointment_booked
        what = what.replace("_", " ")
        return f"{what} {done}", f"{'an' if what[:1] in 'aeiou' else 'a'} {what} was {done}", f"no {what} was {done}"
    if atom.kind == "step":
        node = config.node_by_id(atom.ref)
        name = node.name if node else atom.ref
        return f"reached {name}", f"the call reached {name}", f"the call never reached {name}"
    if atom.kind == "transition":
        name = next((e.function for e in _edges(config) if e.id == atom.ref), atom.ref)
        return name, name, f"never {name}"
    if atom.kind == "field":
        return f"{atom.ref} noted", f"{atom.ref} was noted", f"{atom.ref} was never noted"
    verb = {"tool_ok": "worked", "tool_failed": "failed"}.get(atom.kind, "ran")
    return f"{atom.ref} {verb}", f"{atom.ref} {verb}", f"{atom.ref} never {verb}"
