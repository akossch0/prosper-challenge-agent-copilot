#
# Mount our routers on a FastAPI app (Pipecat's runner app in bot.py, a bare app in
# tests) and make sure the database exists and is seeded when the app starts.
#
# The runner's main() later adds its own routes (/start, /api/offer, /client, ...) to
# the same module-level app and wraps any existing lifespan with its own
# (pipecat/runner/run.py, _add_lifespan_to_app), so routes and the startup hook
# registered here at import time survive main().
#

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from loguru import logger

from copilot import chats, findings, proposals

from . import api, dev, settings, store, text_calls
from .db import session_scope
from .seed import ensure_seeded, stale_baselines


def mount(app: FastAPI) -> FastAPI:
    """Idempotent: bot.py may be imported twice (as __main__ and as `bot`)."""
    if getattr(app.state, "prosper_mounted", False):
        return app
    app.state.prosper_mounted = True
    api.add_error_handlers(app)
    app.include_router(api.router)
    app.include_router(dev.router)

    previous = app.router.lifespan_context

    @asynccontextmanager
    async def prosper_lifespan(a: FastAPI):
        seeded = ensure_seeded()
        logger.info(f"Database {settings.db_path()} ready{' (seeded)' if seeded else ''}")
        if settings.dev():
            with session_scope() as s:
                stale = stale_baselines(s)
            if stale:
                logger.warning(
                    f"Seeded baselines {', '.join(stale)} no longer match backend/baselines/*.json: "
                    "this database was seeded from older files. Run `make seed` (wipes the database) "
                    "to load the current baselines."
                )
        with session_scope() as s:  # batches are in-process: a restart orphans running ones
            store.fail_running_batches(s, "the server restarted before the batch finished")
            proposals.fail_interrupted(s)
            chats.mark_interrupted(s)
            for agent in store.list_agents(s):
                findings.name_again(s, agent["id"])
        async with previous(a) as state:
            yield state
        await chats.close_all()
        await text_calls.close_all()

    app.router.lifespan_context = prosper_lifespan
    return app


def create_app() -> FastAPI:
    """A standalone app with just our routes (tests, tools)."""
    return mount(FastAPI())


def mount_frontend(app: FastAPI, dist) -> FastAPI:
    """Serve a built frontend (`dist/` with index.html) at / — `make demo`.

    The mount is added when the app starts, i.e. after the runner's main() registered
    /start, /client, /sessions and /api/offer, so it is the last route and never shadows
    them or our /api routes. The runner's own GET / (a redirect to /client/) is removed
    so / is the frontend.
    """
    from pathlib import Path

    from fastapi.staticfiles import StaticFiles
    from starlette.routing import Route

    dist = Path(dist)
    if getattr(app.state, "prosper_frontend", None):
        return app
    app.state.prosper_frontend = str(dist)
    previous = app.router.lifespan_context

    @asynccontextmanager
    async def frontend_lifespan(a: FastAPI):
        a.router.routes[:] = [
            r for r in a.router.routes if not (isinstance(r, Route) and r.path == "/" and "GET" in (r.methods or ()))
        ]
        a.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
        logger.info(f"Serving the frontend from {dist} at /")
        async with previous(a) as state:
            yield state

    app.router.lifespan_context = frontend_lifespan
    return app
