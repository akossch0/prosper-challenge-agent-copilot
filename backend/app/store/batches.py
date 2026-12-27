# Batch runs.

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, select

from ..db import iso, utcnow
from ..models import BatchRun
from .config import NotFound


def create_batch(session: Session, items: list[dict], *, model: Optional[str] = None) -> BatchRun:
    """items: [{scenario_id, version}]; each starts pending."""
    batch = BatchRun(
        model=model,
        items=[
            {
                "scenario_id": it["scenario_id"],
                "version": it.get("version"),
                "status": "pending",
                "call_id": None,
                "passed": None,
                "failed": [],
                "failed_check": None,
                "outcome": None,
                "end_step": None,
                "error": None,
            }
            for it in items
        ],
    )
    session.add(batch)
    session.flush()
    return batch


def get_batch(session: Session, batch_id: str) -> BatchRun:
    batch = session.get(BatchRun, batch_id)
    if batch is None:
        raise NotFound(f"batch run {batch_id} not found")
    return batch


def update_batch_item(session: Session, batch_id: str, index: int, **changes: Any) -> BatchRun:
    batch = get_batch(session, batch_id)
    items = [dict(i) for i in batch.items]
    items[index].update(changes)
    batch.items = items
    flag_modified(batch, "items")
    session.add(batch)
    session.flush()
    return batch


def finish_batch(session: Session, batch_id: str, *, status: str = "done", error: Optional[str] = None) -> BatchRun:
    batch = get_batch(session, batch_id)
    batch.status = status
    batch.error = error
    batch.finished_at = utcnow()
    session.add(batch)
    session.flush()
    return batch


def fail_running_batches(session: Session, reason: str) -> int:
    """Mark batches left running by a stopped process as error. Returns how many."""
    rows = list(session.exec(select(BatchRun).where(BatchRun.status == "running")).all())
    for b in rows:
        b.status, b.error, b.finished_at = "error", reason, utcnow()
        session.add(b)
    session.flush()
    return len(rows)


def batch_dict(batch: BatchRun) -> dict:
    items = batch.items or []
    done = [i for i in items if i.get("status") == "done"]
    return {
        "id": batch.id,
        "status": batch.status,
        "model": batch.model,
        "error": batch.error,
        "created_at": iso(batch.created_at),
        "finished_at": iso(batch.finished_at),
        "items": items,
        "summary": {
            "total": len(items),
            "done": len(done),
            "passed": sum(1 for i in done if i.get("passed") is True),
            "failed": sum(1 for i in done if i.get("passed") is False),
            "running": sum(1 for i in items if i.get("status") == "running"),
            "pending": sum(1 for i in items if i.get("status") == "pending"),
        },
    }
