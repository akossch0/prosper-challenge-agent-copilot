# Health, the document schema, mock tools and records, and stateless checks (validate, diff).

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from agent_builder.diff import diff as diff_agents
from agent_builder.schema import agent_json_schema
from mocks.dataset import list_records
from mocks.tools import list_tools

from .. import APP_VERSION, store
from ..db import get_engine
from .common import canonical_or_422

router = APIRouter()


class ConfigBody(BaseModel):
    config: dict[str, Any]


class DiffBody(BaseModel):
    a: dict[str, Any]
    b: dict[str, Any]


@router.get("/health")
def health() -> dict:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        db = "ok"
    except Exception as e:  # report, don't raise: health must answer
        db = f"error: {e}"
    return {"ok": db == "ok", "db": db, "version": APP_VERSION}


@router.get("/schema/agent")
def schema_agent() -> dict:
    return agent_json_schema()


@router.get("/tools")
def tools() -> list[dict]:
    return list_tools()


@router.get("/records")
def records() -> list[dict]:
    return list_records()


@router.post("/validate")
def validate_config(body: ConfigBody) -> dict:
    cfg = canonical_or_422(body.config)
    return {"problems": store.problem_dicts(cfg)}


@router.post("/diff")
def diff_configs(body: DiffBody) -> dict:
    return {"diff": diff_agents(canonical_or_422(body.a), canonical_or_422(body.b))}
