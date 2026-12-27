#
# App-level error handlers: what the store, a refused start and a dead text call mean over
# HTTP. Routes let these exceptions through instead of catching them one by one.
#

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from copilot.chats import RunActive, UnknownModel
from copilot.ops import OpError
from copilot.proposals import ProposalError
from harness.batch import BatchError

from .. import store, text_calls
from ..launch import LaunchError


def _answer(status: int, detail) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": jsonable_encoder(detail)})


def _not_found(_request: Request, e: Exception) -> JSONResponse:
    return _answer(404, str(e))


def _invalid_agent(_request: Request, e: store.InvalidAgent) -> JSONResponse:
    return _answer(422, {"code": "invalid_agent", "message": str(e), "problems": e.problems})


def _stale_draft(_request: Request, e: store.StaleDraft) -> JSONResponse:
    detail = {
        "code": "stale_draft",
        "message": str(e),
        "base_revision": e.base_revision,
        "revision": e.draft["revision"],
        "draft": e.draft,
    }
    return _answer(409, detail)


def _refused_start(_request: Request, e: LaunchError) -> JSONResponse:
    """The same codes as a voice start's prosper.error."""
    return _answer(422, {"code": e.code, "message": e.message, **e.details})


def _proposal_error(_request: Request, e: ProposalError) -> JSONResponse:
    return _answer(409, {"code": e.code, "message": e.message, **e.details})


def _op_error(_request: Request, e: OpError) -> JSONResponse:
    return _answer(422, {"code": "bad_op", "message": str(e)})


def _run_active(_request: Request, e: RunActive) -> JSONResponse:
    return _answer(409, {"code": "run_active", "message": str(e)})


def _unknown_model(_request: Request, e: UnknownModel) -> JSONResponse:
    return _answer(422, {"code": "unknown_model", "message": str(e)})


def _batch_error(_request: Request, e: BatchError) -> JSONResponse:
    return _answer(e.status, str(e))


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(store.NotFound, _not_found)
    app.add_exception_handler(text_calls.NotLive, _not_found)
    app.add_exception_handler(store.InvalidAgent, _invalid_agent)
    app.add_exception_handler(store.StaleDraft, _stale_draft)
    app.add_exception_handler(LaunchError, _refused_start)
    app.add_exception_handler(RunActive, _run_active)
    app.add_exception_handler(UnknownModel, _unknown_model)
    app.add_exception_handler(ProposalError, _proposal_error)
    app.add_exception_handler(OpError, _op_error)
    app.add_exception_handler(BatchError, _batch_error)
