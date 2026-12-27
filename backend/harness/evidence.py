#
# Evidence files for a harness run, under backend/evidence/<run-id>/ (gitignored):
#
#   <scenario>.json       transcript, events, metrics and the verdict with per-assertion evidence
#                         (with --runs N > 1: <scenario>.<n>.json)
#   report.md             one row per call, pass/fail, and for each failure the failing
#                         assertion plus the turn or event that shows it
#
# The call itself is also in the database (source "simulated"), and its verdict is
# copied into Call.meta["verdict"].
#

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from app import store
from app.db import session_scope
from app.settings import EVIDENCE_DIR

from .assertions import AssertionResult, failed_check, first_failure


def run_dir(run_id: str, base: Optional[Path] = None) -> Path:
    d = Path(base or EVIDENCE_DIR) / run_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def verdict_dict(results: list[AssertionResult]) -> dict:
    return {
        "passed": all(r.passed for r in results),
        "failed_check": failed_check(results),  # one plain line for the UI, None when passed
        "assertions": [r.model_dump() for r in results],
    }


def write_call(directory: Path, name: str, payload: dict) -> Path:
    base = Path(directory).resolve()
    path = (base / f"{name}.json").resolve()
    if path.parent != base:
        raise ValueError(f"evidence file name {name!r} leaves {base}")
    path.write_text(json.dumps(payload, indent=2, default=str))
    return path


def attach_verdict(call_id: Optional[str], verdict: dict, evidence_file: Optional[str] = None) -> None:
    """Copy the verdict onto the stored call (meta.verdict), so the UI and the trace route see it."""
    if not call_id:
        return
    with session_scope() as s:
        try:
            call = store.get_call(s, call_id)
        except store.NotFound:
            return
        summary = {
            "passed": verdict["passed"],
            "failed": [a["name"] for a in verdict["assertions"] if not a["passed"]],
            "failed_check": verdict.get("failed_check"),
        }
        if evidence_file:
            summary["evidence_file"] = evidence_file
        call.meta = {**(call.meta or {}), "verdict": summary}
        s.add(call)


def _evidence_line(ev: Optional[dict]) -> str:
    if not ev:
        return "(no evidence)"
    if ev.get("kind") == "turn":
        return f'turn {ev.get("seq")} ({ev.get("role")}, step {ev.get("step")}): "{ev.get("text")}"'
    if ev.get("kind") == "event":
        t = ev.get("type", "")
        extra = {
            k: v
            for k, v in ev.items()
            if k in ("from", "to", "function", "fields", "outcome", "end_step", "tool", "effect_kind", "appointment_id")
        }
        return f"event #{ev.get('seq')} {t} at step {ev.get('step')}: {json.dumps(extra, default=str)}"
    rest = {k: v for k, v in ev.items() if k != "kind"}
    last = rest.pop("last_agent_turn", None)
    line = f"call: {json.dumps(rest, default=str)}"
    if last:
        line += f'; last agent turn {last.get("seq")}: "{last.get("text")}"'
    return line


def write_report(directory: Path, rows: list[dict], *, title: str = "Harness run") -> Path:
    """rows: [{scenario, model, file, call_id, outcome, end_step, passed, assertions, turns, duration_s}]"""
    n_pass = sum(1 for r in rows if r["passed"])
    lines = [
        f"# {title}",
        "",
        f"{n_pass} of {len(rows)} calls passed.",
        "",
        "| Scenario | Model | Result | Outcome | End step | Turns | Time (s) | Call | File |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['scenario']} | {r['model']} | {'PASS' if r['passed'] else 'FAIL'} | {r.get('outcome')} | "
            f"{r.get('end_step')} | {r.get('turns')} | {r.get('duration_s')} | {r.get('call_id')} | {r.get('file')} |"
        )
    failures = [r for r in rows if not r["passed"]]
    if failures:
        lines += ["", "## Failures", ""]
        for r in failures:
            lines.append(f"### {r['scenario']} ({r['model']}), {r.get('file')}")
            lines.append("")
            if r.get("error"):
                lines.append(f"- Run error: {r['error']}")
            for a in r.get("assertions", []):
                if a["passed"]:
                    continue
                lines.append(
                    f"- `{a['name']}` failed: expected {json.dumps(a.get('expected'), default=str)}, "
                    f"got {json.dumps(a.get('actual'), default=str)} ({a.get('detail')})"
                )
                lines.append(f"  - Evidence: {_evidence_line(a.get('evidence'))}")
            first = first_failure([AssertionResult(**a) for a in r.get("assertions", [])])
            if first is None and not r.get("error"):
                lines.append("- (no failing assertion recorded)")
            lines.append("")
    path = Path(directory) / "report.md"
    path.write_text("\n".join(lines) + "\n")
    return path
