# Agents, their draft (autosave, RFC 6902 patch, diff) and their versions.

from __future__ import annotations

from contextlib import suppress
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from agent_builder.diff import diff as diff_agents
from agent_builder.patch import PatchError, patch_agent
from agent_builder.schema import AgentConfig
from copilot import chats, gate, news, proposals, stream, versions

from .. import store, tasks
from ..db import get_session
from ..models import Draft
from ..rule_checks import newly_broken, would_break
from .common import canonical_or_422, shape_error, version_ref

router = APIRouter()


def _announce(draft: Draft, by: str) -> None:
    gate.draft_changed(draft, by)


class DraftBody(BaseModel):
    config: dict[str, Any]
    base_revision: Optional[int] = None  # the revision this edit started from; 409 stale_draft if it moved on


class CreateAgentBody(BaseModel):
    name: Optional[str] = None
    mode: Literal["blank", "duplicate", "import"] = "blank"
    # Blank only: duplicate and import keep the source's direction. There is no switch afterwards.
    direction: Literal["incoming", "outgoing"] = "incoming"
    from_agent_id: Optional[str] = None
    config: Optional[dict[str, Any]] = None


class RenameBody(BaseModel):
    name: str


class VersionBody(BaseModel):
    message: Optional[str] = None  # what it does; without one it is worked out from the edits


class PatchBody(BaseModel):
    ops: list[Any]
    dry_run: bool = False
    base_revision: Optional[int] = None


@router.get("/agents")
def list_agents(session: Session = Depends(get_session)) -> list[dict]:
    out = []
    for row in store.list_agents(session):
        with suppress(store.NotFound):  # deleted while the list was read
            out.append({**row, **news.of_agent(session, row["id"])})
    return out


@router.post("/agents", status_code=201)
def create_agent(body: CreateAgentBody, session: Session = Depends(get_session)) -> dict:
    if body.mode == "blank":
        config = AgentConfig(name=body.name or "Untitled agent", direction=body.direction).to_dict()
        name = None
    elif body.mode == "duplicate":
        if not body.from_agent_id:
            raise HTTPException(status_code=422, detail="duplicate needs from_agent_id")
        source = store.get_draft(session, body.from_agent_id)
        config = dict(source.config)
        name = body.name or f"{config.get('name', 'Agent')} (copy)"
    else:  # import
        if body.config is None:
            raise HTTPException(status_code=422, detail="import needs config")
        config = canonical_or_422(body.config)
        clashes = [p for p in store.problem_dicts(config) if p["code"] == "duplicate_name"]
        if clashes:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "name_clash",
                    "message": "Not imported: " + " ".join(p["message"] for p in clashes),
                    "problems": clashes,
                },
            )
        name = body.name
    agent = store.create_agent(session, config, name=name)
    if body.mode == "duplicate":  # calls and versions start fresh
        store.copy_scenarios(session, body.from_agent_id, agent.id)
        store.copy_seeds(session, body.from_agent_id, agent.id)
    session.commit()
    return store.agent_detail(session, agent.id)


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str, session: Session = Depends(get_session)) -> dict:
    return store.agent_detail(session, agent_id)


@router.patch("/agents/{agent_id}")
def rename_agent(agent_id: str, body: RenameBody, session: Session = Depends(get_session)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="name must not be empty")
    store.rename_agent(session, agent_id, name)
    session.commit()
    _announce(store.get_draft(session, agent_id), "rename")
    return store.agent_detail(session, agent_id)


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: str, session: Session = Depends(get_session)) -> Response:
    # Text calls only: a voice call survives its agent (the recorder stops writing, the call goes on).
    live = [h.call_id or "(starting)" for h in tasks.holds_on(agent_id, "text")]
    if live:
        raise HTTPException(
            status_code=409,
            detail=f"agent {agent_id} has {len(live)} live text call(s); end them first: {', '.join(live)}",
        )
    await chats.close_all(agent_id)
    for p in proposals.list_for(session, agent_id):
        gate.stop(p.id)
    store.delete_agent(session, agent_id)
    session.commit()
    stream.forget(agent_id)
    return Response(status_code=204)


@router.put("/agents/{agent_id}/draft")
def save_draft(agent_id: str, body: DraftBody, session: Session = Depends(get_session)) -> dict:
    cfg = canonical_or_422(body.config)
    draft = store.save_draft(session, agent_id, cfg, base_revision=body.base_revision)
    session.commit()
    _announce(draft, "save")
    return {"draft": store.draft_dict(draft), "problems": store.problem_dicts(draft.config)}


@router.post("/agents/{agent_id}/draft/patch")
def patch_draft(agent_id: str, body: PatchBody, session: Session = Depends(get_session)) -> dict:
    """RFC 6902 ops over the draft. dry_run never writes. Bad op or bad result shape: 422."""
    draft = store.get_draft(session, agent_id)
    current = store.canonical(draft.config)
    # What the ops were computed on is what gets replaced, also when the caller names no revision.
    revision = draft.revision if body.base_revision is None else body.base_revision
    try:
        result = patch_agent(current, body.ops)
    except PatchError as e:
        raise HTTPException(status_code=422, detail=e.to_dict()) from None
    except ValidationError as e:
        raise shape_error(e) from None
    config = result.config.to_dict()
    if not body.dry_run:
        draft = store.save_draft(session, agent_id, config, base_revision=revision)
        session.commit()
        _announce(draft, "save")
    return {
        "config": config,
        "revision": draft.revision,
        "problems": [p.model_dump() for p in result.problems],
        "diff": result.diff,
        "applied": not body.dry_run,
    }


@router.get("/agents/{agent_id}/diff")
def diff_agent(
    agent_id: str,
    from_: Optional[str] = Query(default=None, alias="from"),
    to: str = Query(default="draft"),
    session: Session = Depends(get_session),
) -> dict:
    """Diff two states of one agent: a version number or "draft". `from` defaults to the latest version."""
    for ref in (from_, to):
        if ref is not None:
            version_ref(ref)
    if from_ is None:
        latest = store.latest_version(session, store.get_agent(session, agent_id).id)
        if latest is None:
            raise store.NotFound(f"agent {agent_id} has no version")
        from_ = str(latest.number)
    a = store.config_at(session, agent_id, from_)
    b = store.config_at(session, agent_id, to)
    return {"from": from_, "to": to, "diff": diff_agents(a, b)}


@router.get("/agents/{agent_id}/draft/edits")
def draft_edits(agent_id: str, session: Session = Depends(get_session)) -> dict:
    """What is in the draft and in no version yet."""
    return store.draft_edits(session, agent_id)


# ---- versions -------------------------------------------------------------------------


@router.post("/agents/{agent_id}/versions")
def create_version(
    agent_id: str, response: Response, body: Optional[VersionBody] = None, session: Session = Depends(get_session)
) -> dict:
    message = (body.message or "").strip() if body else ""
    changes = proposals.changes_since(session, agent_id)
    version, created = store.create_version(session, agent_id, changes=changes, message=message)
    session.commit()
    if created:
        gate.announce_moved(agent_id)
    response.status_code = 201 if created else 200
    return {"version": store.version_summary(session, version, with_config=True), "created": created}


@router.get("/agents/{agent_id}/json")
def agent_json(agent_id: str, ref: str = Query("draft"), session: Session = Depends(get_session)) -> dict:
    """The whole agent document (steps, global transitions, inputs), read-only.

    `ref` is "draft" (default) or a version number.
    """
    return store.config_at(session, agent_id, version_ref(ref))


@router.get("/agents/{agent_id}/versions")
def list_versions(agent_id: str, session: Session = Depends(get_session)) -> list[dict]:
    """Each with its edits against the version before it."""
    return [store.version_summary(session, v, with_edits=True) for v in store.list_versions(session, agent_id)]


@router.get("/agents/{agent_id}/versions/{number}")
def get_version(agent_id: str, number: int, session: Session = Depends(get_session)) -> dict:
    version = store.get_version(session, agent_id, number)
    out = store.version_summary(session, version, with_config=True)
    out["problems"] = store.problem_dicts(version.config)
    return out


@router.patch("/agents/{agent_id}/versions/{number}")
def reword_version(agent_id: str, number: int, body: VersionBody, session: Session = Depends(get_session)) -> dict:
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(status_code=422, detail="message must not be empty")
    version = store.get_version(session, agent_id, number)
    store.set_version_message(session, version, message)
    session.commit()
    return store.version_summary(session, version, with_edits=True)


@router.get("/agents/{agent_id}/versions/{number}/restore-check")
def check_restore(agent_id: str, number: int, session: Session = Depends(get_session)) -> dict:
    """The checks that hold on the draft and would not on this version. Restoring is never refused."""
    draft, old = (AgentConfig.from_dict(store.config_at(session, agent_id, ref)) for ref in ("draft", number))
    return {"breaks": would_break(draft, old)}


@router.get("/agents/{agent_id}/versions/{number}/breaks")
def check_version(agent_id: str, number: int, session: Session = Depends(get_session)) -> dict:
    """The guidelines this version breaks and the one before it didn't. Saving is never refused."""
    after = AgentConfig.from_dict(store.config_at(session, agent_id, number))
    if number == 1:
        return {"breaks": []}
    before = AgentConfig.from_dict(store.config_at(session, agent_id, number - 1))
    return {"breaks": newly_broken(before, after)}


@router.post("/agents/{agent_id}/versions/{number}/restore")
def restore_version(agent_id: str, number: int, session: Session = Depends(get_session)) -> dict:
    """Put a version back into the draft, as a new version. What was in no version yet gets one of its own first."""
    config = store.get_version(session, agent_id, number).config
    put = versions.go_back(session, agent_id, config, number)
    session.commit()
    _announce(put.draft, "restore")
    return versions.as_dict(session, put)
