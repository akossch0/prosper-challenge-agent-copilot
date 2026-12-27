#
# HTTP API (prefix /api), mounted on Pipecat's runner app by bot.py (app/server.py).
# Saving is never blocked by validation
# problems; only a shape error (pydantic) returns 422.
#
# One module per area. Store and launch errors become responses in errors.py.
#

from fastapi import APIRouter

from . import agents, calls, copilot, demo, findings, guidelines, meta, proposals, scenarios, text_calls
from .errors import add_error_handlers

router = APIRouter(prefix="/api")
for area in (meta, agents, calls, scenarios, text_calls, guidelines, proposals, copilot, findings, demo):
    router.include_router(area.router)

__all__ = ["add_error_handlers", "router"]
