#
# Batch runs: a set of stored scenarios run against chosen versions.
#
#   batch_id = plan_batch(scenario_ids, versions=None, model=None)   # BatchRun row, items pending
#   start_batch(batch_id)                                            # background asyncio task
#
# Items are scenarios x versions (versions default: each scenario's agent's latest), or with `draft`
# the scenarios on their agents' drafts as they are when the call begins: version null.
# They run in parallel, at most MAX_PARALLEL at a time, each as a simulated call through
# run_one (stored call, assertions, evidence in backend/evidence/<batch_id>/). Each item's
# row in BatchRun.items goes pending -> running -> done as it happens, so a poller sees
# results as soon as they land. The batch ends done (or error if the runner itself broke).
#

from __future__ import annotations

import asyncio
from typing import Optional

from loguru import logger

from agent_builder.schema import AgentConfig
from app import store, tasks
from app.db import session_scope
from app.settings import load_env

from . import run as harness_run
from .evidence import run_dir, write_report
from .runner import RunOptions
from .scenarios import Scenario

MAX_PARALLEL = 4


class BatchError(ValueError):
    """The request names something that cannot run (unknown scenario, missing version)."""

    def __init__(self, message: str, *, status: int = 422):
        super().__init__(message)
        self.status = status


def plan_batch(
    scenario_ids: list[str],
    versions: Optional[list[int]] = None,
    model: Optional[str] = None,
    *,
    draft: bool = False,
) -> str:
    """Check the request and create the BatchRun row. Returns its id."""
    if not scenario_ids:
        raise BatchError("scenario_ids is empty")
    # A repeated (scenario, version) would run twice and write the same evidence file.
    scenario_ids = list(dict.fromkeys(scenario_ids))
    versions = list(dict.fromkeys(int(v) for v in versions)) if versions else versions
    items: list[dict] = []
    with session_scope() as s:
        for sid in scenario_ids:
            try:
                sc = store.get_scenario(s, sid)
            except store.NotFound as e:
                raise BatchError(str(e), status=404) from None
            if draft:
                items.append({"scenario_id": sid, "version": None})
            elif versions:
                for v in versions:
                    try:
                        store.get_version(s, sc.agent_id, int(v))
                    except store.NotFound as e:
                        raise BatchError(str(e)) from None
                    items.append({"scenario_id": sid, "version": int(v)})
            else:
                latest = store.latest_version(s, sc.agent_id)
                if latest is None:
                    raise BatchError(f"agent {sc.agent_id} has no saved version")
                items.append({"scenario_id": sid, "version": latest.number})
        batch = store.create_batch(s, items, model=model)
        return batch.id


def start_batch(batch_id: str, *, runner=None) -> asyncio.Task:
    """Run the batch in the background on the current event loop."""
    return tasks.spawn(run_batch(batch_id, runner=runner), name=f"batch-{batch_id}", kind="batch")


async def run_batch(batch_id: str, *, runner=None) -> None:
    """Run every item (bounded parallelism), updating the row as each finishes."""
    run = runner or harness_run.run_one
    try:
        load_env()
        with session_scope() as s:
            batch = store.get_batch(s, batch_id)
            items = [dict(i) for i in batch.items]
            model = batch.model
            specs = {}
            for i in items:  # a scenario deleted since the batch was planned fails its own items only
                try:
                    specs[i["scenario_id"]] = store.scenario_spec(store.get_scenario(s, i["scenario_id"]))
                except store.NotFound:
                    pass
        directory = run_dir(batch_id)
        sem = asyncio.Semaphore(MAX_PARALLEL)
        rows: list[Optional[dict]] = [None] * len(items)

        def update(index: int, **changes) -> None:
            with session_scope() as s:
                store.update_batch_item(s, batch_id, index, **changes)

        async def one(index: int, item: dict) -> None:
            async with sem:
                update(index, status="running")
                on_draft = item["version"] is None
                name = f"{item['scenario_id']}.{'draft' if on_draft else 'v' + str(item['version'])}"
                try:
                    if item["scenario_id"] not in specs:
                        raise LookupError(f"scenario {item['scenario_id']} was deleted")
                    scenario = Scenario.model_validate(specs[item["scenario_id"]])
                    config = None
                    if on_draft:
                        with session_scope() as s:
                            config = AgentConfig.from_dict(store.config_at(s, scenario.agent, "draft"))
                    opts = RunOptions(
                        model=model,
                        run_id=batch_id,
                        version=item["version"],
                        config=config,
                        meta={"batch_id": batch_id, **({"on_draft": True} if on_draft else {})},
                        # The item carries its call id while running, so the UI can stream the call.
                        on_call_started=lambda call_id, index=index: update(index, call_id=call_id),
                    )
                    row = await run(scenario, opts, directory, file_name=name)
                except Exception as e:  # one broken item must not stop the others
                    logger.exception(f"[batch {batch_id}] {name} failed")
                    row = {
                        "scenario": item["scenario_id"],
                        "model": model,
                        "file": f"{name}.json",
                        "passed": False,
                        "error": f"{type(e).__name__}: {e}",
                        "assertions": [],
                        "failed_check": f"the run failed: {e}",
                    }
                rows[index] = row
                update(
                    index,
                    status="done",
                    call_id=row.get("call_id"),
                    passed=row.get("passed"),
                    failed=[a["name"] for a in row.get("assertions", []) if not a["passed"]],
                    failed_check=row.get("failed_check"),
                    outcome=row.get("outcome"),
                    end_step=row.get("end_step"),
                    error=row.get("error"),
                )

        await asyncio.gather(*(one(i, it) for i, it in enumerate(items)))
        write_report(directory, [r for r in rows if r], title=f"Batch run {batch_id}")
        with session_scope() as s:
            store.finish_batch(s, batch_id, status="done")
    except Exception as e:
        logger.exception(f"[batch {batch_id}] failed")
        with session_scope() as s:
            store.finish_batch(s, batch_id, status="error", error=f"{type(e).__name__}: {e}")


__all__ = ["MAX_PARALLEL", "BatchError", "plan_batch", "run_batch", "start_batch"]
