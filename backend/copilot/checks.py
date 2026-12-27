#
# What is known about a change without a single call: lint, and the graph check of every guideline check.
# Free, instant, and always about the draft as it is now, so nothing here is ever stored or out of date.
#
#   free(base, config, targets)            # {"graph", "reasons", "lint", "rules"}
#   stored_calls(session, agent_id, ...)   # what the checks a change is for find in the production calls
#

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from sqlmodel import Session, func, select

from agent_builder.rules import applies_when, check_graph
from agent_builder.schema import AgentConfig
from app import store
from app.models import Call
from app.rule_checks import over_calls

WORKED = ("enforced", "not_enforced")  # the check could be made, whatever it said


def free(base: dict, config: dict, targets: list[str]) -> dict[str, Any]:
    """`targets` are the checks the change is for, by id. A check it adds always counts as one."""
    return json.loads(_free(json.dumps(base, sort_keys=True), json.dumps(config, sort_keys=True), tuple(targets)))


@lru_cache(maxsize=256)
def _free(base_json: str, config_json: str, targets: tuple[str, ...]) -> str:
    base, config = (AgentConfig.from_dict(json.loads(x)) for x in (base_json, config_json))
    reasons: list[str] = []
    old = {(p["code"], p["message"]) for p in store.problem_dicts(base.to_dict())}
    new = [p for p in store.problem_dicts(config.to_dict()) if (p["code"], p["message"]) not in old]
    errors = [p for p in new if p["severity"] == "error"]
    reasons += [p["message"] for p in errors]
    before_rules = {r.id: r for r in base.rules}
    # A check alone says what should hold. That the agent can still break it is why it is there.
    changes_agent = store.config_hash(base) != store.config_hash(config)
    rows = []
    for rule in config.rules:
        before, after = check_graph(rule, base), check_graph(rule, config)
        target = rule.id in targets or rule != before_rules.get(rule.id)
        regressed = before.status == "enforced" and after.status != "enforced"
        if before.status in WORKED and after.status not in WORKED:
            reasons.append(f"'{rule.text}' can't be checked any more. {_named(after.reason, base)}")
        elif regressed:
            reasons.append(f"'{rule.text}' was enforced and no longer is. {after.reason}")
        elif target and after.status not in WORKED:
            reasons.append(f"'{rule.text}' can't be checked. {after.reason}")
        elif target and after.status == "not_enforced" and changes_agent:
            reasons.append(f"'{rule.text}' can still be broken. {after.reason}")
        rows.append(
            {
                "rule_id": rule.id,
                "text": rule.text,
                "guideline_id": rule.guideline_id,
                "good_endings_only": rule.endings == "good",
                "target": target,
                "before": before.model_dump(mode="json") if base.nodes else None,
                "after": after.model_dump(mode="json"),
                "regressed": regressed,
            }
        )
    return json.dumps(
        {
            "graph": "failed" if reasons else "passed",
            "reasons": [{"from": "graph", "text": r} for r in reasons],
            "lint": {
                "passed": not errors,
                "new_errors": errors,
                "new_warnings": [p for p in new if p["severity"] == "warning"],
            },
            "rules": rows,
        }
    )


def _named(text: str, config: AgentConfig) -> str:
    """The text with names in place of the ids of steps and transitions."""
    edges = [*(e for n in config.nodes for e in n.edges), *config.global_edges]
    for id_, name in [*((n.id, n.name) for n in config.nodes), *((e.id, e.function) for e in edges)]:
        text = text.replace(id_, name)
    return text


_stored: dict[tuple, list[dict]] = {}


def stored_calls(session: Session, agent_id: str, config: dict, rule_ids: list[str]) -> list[dict]:
    """How often the production calls broke these checks."""
    rules = [r for r in AgentConfig.from_dict(config).rules if r.id in rule_ids]
    if not rules:
        return []
    stamp = session.exec(select(func.count(), func.max(Call.started_at)).where(Call.agent_id == agent_id)).one()
    key = (agent_id, str(stamp), json.dumps([r.model_dump(mode="json") for r in rules], sort_keys=True))
    if key not in _stored:
        if len(_stored) > 200:
            _stored.clear()
        _stored[key] = _rows(session, agent_id, rules, AgentConfig.from_dict(config))
    return _stored[key]


def _rows(session: Session, agent_id: str, rules: list, config: AgentConfig) -> list[dict]:
    found = over_calls(session, agent_id, rules)
    return [{**_row(r.id, found[r.id]), "about": applies_when(r, config)} for r in rules if r.id in found]


def _row(rule_id: str, found: dict) -> dict:
    def side(row: dict) -> dict:
        return {
            "triggered": row["triggered"],
            "violated": row["violated"],
            "call_ids": [v["call_id"] for v in row["violations"]],
        }

    return {
        "rule_id": rule_id,
        **side(found),
        "outside": side(found["outside"]) if found["outside"] else None,
        "versions": found["versions"],
        "on_versions": found["checked"],
        "all_calls": found["all_calls"],
    }


def uncovered(config: dict, base: dict, ops: list[dict], extra: list[str]) -> list[dict]:
    """The guideline lines a change is about that no check covers: those its steps and transitions come from, the
    ones it names, and `extra`."""
    after = AgentConfig.from_dict(config)
    ids = set(extra)
    for op in ops:
        for part in (op, op.get("step"), op.get("onward")):
            if isinstance(part, dict):
                ids |= set(part.get("from_lines") or [])
    old = {n.id: n for n in AgentConfig.from_dict(base).nodes}
    for node in after.nodes:
        if node != old.get(node.id):
            ids |= set(node.meta.get("guideline_ids") or [])
    return [{"id": g.id, "text": g.text} for g in after.guidelines if g.id in ids and not g.checks]
