#
# Run scenarios as simulated calls: call, assert, write evidence, attach the verdict.
#
#   scenarios = load_scenarios(agent="clinic_scheduler")      # from the Scenario table
#   rows = await run_scenarios(scenarios, model="gpt-6.1-terra")
#

from __future__ import annotations

from pathlib import Path
from typing import Optional

from loguru import logger

from app.launch import LaunchError
from app.settings import provenance_enabled

from .assertions import evaluate
from .evidence import attach_verdict, run_dir, verdict_dict, write_call, write_report
from .provenance import check_provenance, openai_judge
from .runner import RunOptions, new_run_id, run_call
from .scenarios import Scenario, ScenarioError


def load_scenarios(agent: Optional[str] = None, scenario: Optional[str] = None) -> list[Scenario]:
    """Scenarios from the database (seeded from personas/ on first use), sorted by id."""
    from app import store
    from app.db import session_scope
    from app.seed import ensure_seeded

    ensure_seeded()
    with session_scope() as s:
        if scenario:
            try:
                rows = [store.get_scenario(s, scenario)]
            except store.NotFound:
                rows = []
        else:
            rows = store.list_scenarios(s)
        specs = [store.scenario_spec(r) for r in rows]
    out = [Scenario.model_validate(spec) for spec in specs]
    if agent:
        out = [x for x in out if x.agent == agent]
    return sorted(out, key=lambda x: x.id)


async def run_one(
    scenario: Scenario,
    options: RunOptions,
    directory: Path,
    *,
    file_name: Optional[str] = None,
    raise_launch_errors: bool = False,
) -> dict:
    """Run, assert, write <scenario>.json, attach the verdict to the call. Returns a report row."""
    name = file_name or scenario.id
    try:
        call = await run_call(scenario, options)
    except ScenarioError as e:
        # A {{record.*}} the record cannot fill (the record changed since the scenario was
        # saved): this row fails, the rest of the run goes on.
        logger.error(f"[{scenario.id}] cannot resolve the scenario: {e}")
        write_call(directory, name, {"scenario": scenario.id, "error": {"code": "invalid_scenario", "message": str(e)}})
        return {
            "scenario": scenario.id,
            "model": options.model or "(agent default)",
            "file": f"{name}.json",
            "passed": False,
            "error": f"[invalid_scenario] {e}",
            "failed_check": f"the scenario could not be resolved: {e}",
            "assertions": [],
        }
    except LaunchError as e:
        if raise_launch_errors:
            raise
        logger.error(f"[{scenario.id}] cannot start: [{e.code}] {e.message}")
        payload = {"scenario": scenario.id, "error": {"code": e.code, "message": e.message, **e.details}}
        write_call(directory, name, payload)
        return {
            "scenario": scenario.id,
            "model": options.model or "(agent default)",
            "file": f"{name}.json",
            "passed": False,
            "error": f"[{e.code}] {e.message}",
            "failed_check": f"the call could not start: {e.message}",
            "assertions": [],
        }
    results = evaluate(scenario.resolved().expect, call.as_call())
    # Every collected value must come from the caller's words (PROSPER_PROVENANCE=0 skips the
    # LLM judgment for values the cheap check cannot place; the test suite sets it).
    judge = openai_judge if provenance_enabled() else None
    results += await check_provenance(call.as_call(), judge=judge)
    verdict = verdict_dict(results)
    payload = {**call.to_dict(), "expect": scenario.resolved().expect.model_dump(), "verdict": verdict}
    write_call(directory, name, payload)
    attach_verdict(call.call_id, verdict, evidence_file=str(Path(directory) / f"{name}.json"))
    logger.info(
        f"[{scenario.id}] {'PASS' if verdict['passed'] else 'FAIL'} outcome={call.outcome} "
        f"end={call.end_step} path={' > '.join(call.path)}"
    )
    return {
        "scenario": scenario.id,
        "model": call.model,
        "file": f"{name}.json",
        "call_id": call.call_id,
        "outcome": call.outcome,
        "end_step": call.end_step,
        "turns": len(call.turns),
        "duration_s": call.duration_s,
        "passed": verdict["passed"],
        "failed_check": verdict["failed_check"],
        "assertions": verdict["assertions"],
        # The reason an errored call stopped (caller failure, overall timeout) when no
        # pipeline error explains it.
        "error": "; ".join(call.errors) if call.errors else (call.end_reason if call.outcome == "error" else None),
        "agent_turns": call.agent_turns,
        "agent_usage": call.agent_usage,
        "caller_usage": call.caller_usage,
    }


async def run_scenarios(
    scenarios: list[Scenario],
    *,
    model: Optional[str] = None,
    runs: int = 1,
    run_id: Optional[str] = None,
    caller_model: Optional[str] = None,
    version: Optional[int] = None,
    base_dir: Optional[Path] = None,
    title: str = "Harness run",
) -> tuple[str, Path, list[dict]]:
    """Run every scenario `runs` times (sequentially). Returns (run_id, directory, rows)."""
    from app.seed import ensure_seeded

    ensure_seeded()
    run_id = run_id or new_run_id()
    directory = run_dir(run_id, base_dir)
    rows: list[dict] = []
    for scenario in scenarios:
        for n in range(1, runs + 1):
            opts = RunOptions(model=model, run_id=run_id, version=version)
            if caller_model:
                opts.caller_model = caller_model
            name = scenario.id if runs == 1 else f"{scenario.id}.{n}"
            rows.append(await run_one(scenario, opts, directory, file_name=name))
    write_report(directory, rows, title=f"{title} {run_id}")
    return run_id, directory, rows
