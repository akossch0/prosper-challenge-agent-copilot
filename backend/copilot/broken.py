#
# Which stored calls broke a guideline.
#
# Every check under a guideline line is run over the calls of one version, by code, with no model. What this
# returns is kept as findings (findings.py), one per check.
#

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Optional

from agent_builder.rules import TraceResult, check_trace, missing_refs, when_broken
from agent_builder.schema import AgentConfig, Rule


@dataclass
class Case:
    """One stored call."""

    id: str
    outcome: Optional[str]
    end_step: Optional[str]
    events: list[dict]  # flat messages, app.trace


@dataclass
class Broken:
    """One check, with every call that broke it."""

    rule_id: str
    title: str
    detail: str
    calls: list[tuple[str, Optional[int]]]  # (call id, the event that shows it)
    of: int  # the calls it applies to
    guideline_id: Optional[str] = None
    step_ids: list[str] = field(default_factory=list)
    transition_ids: list[str] = field(default_factory=list)


def find(cases: list[Case], config: AgentConfig) -> Iterator[Broken]:
    """`cases` are the calls of one version, `config` is that version, with the draft's guidelines in it."""
    for rule in config.rules:
        if rule.type == "always_reachable" or missing_refs(rule, config):
            continue
        results = _judged(rule, cases, config)
        calls = [(call_id, r.seq) for call_id, r in results.items() if r.status == "violated"]
        if calls:
            yield Broken(
                rule_id=rule.id,
                title=when_broken(rule, config),
                detail=f"{len(calls)} of {len(results)} calls broke the check '{rule.text.rstrip('.')}'",
                calls=calls,
                of=len(results),
                guideline_id=rule.guideline_id,
                step_ids=[a.ref for a in (*rule.a, *rule.b) if a.kind == "step"],
                transition_ids=[a.ref for a in (*rule.a, *rule.b) if a.kind == "transition"],
            )


def applies_to(cases: list[Case], config: AgentConfig, rule_id: Optional[str]) -> set[str]:
    """The calls in which it would have shown, had the check been broken again."""
    rule = next((r for r in config.rules if r.id == rule_id), None)
    return set(_judged(rule, cases, config)) if rule and not missing_refs(rule, config) else set()


def _judged(rule: Rule, cases: list[Case], config: AgentConfig) -> dict[str, TraceResult]:
    """The calls the check applies to, kept or broken. However the call ended: a check about good endings leaves out
    calls that broke off, but what was left undone in them is just as undone."""
    anyhow = rule.model_copy(update={"endings": "any"})
    results = {
        c.id: check_trace(anyhow, c.events, config, {"outcome": c.outcome, "end_step": c.end_step}) for c in cases
    }
    return {call_id: r for call_id, r in results.items() if r.status in ("kept", "violated")}
