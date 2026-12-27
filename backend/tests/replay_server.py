"""The whole app with a copilot that needs no model: for the browser tests (frontend/e2e/replay.spec.ts).

    PROSPER_DB=/tmp/r.db PROSPER_FRONTEND_DIST=../frontend/dist uv run python -m tests.replay_server --port 7945

A question that starts a recording (tests/recordings) replays it: its tools, rules, proposals, gate, stream and apply
run for real, only the model's words and the simulated calls are given. A question ending in "(it fails)" gets
callers that fail with the change, so its checks do too. A test caller run from the list plays a stored call, an event
every REPLAY_PACE seconds, so that it can be watched.
"""

import argparse
import json
import os
from pathlib import Path

import pytest
import uvicorn
from sqlmodel import select

from agent_builder.schema import AgentConfig
from app import settings, store, trace
from app.db import init_db, session_scope
from app.models import Call
from app.seed import ensure_seeded
from app.server import create_app, mount_frontend
from copilot import chats
from harness.seeds import judge, spec_of
from tests.helpers import fake_seed_calls
from tests.replay import replay_runtime

FOLDER = Path(__file__).parent / "recordings"
RECORDINGS = {p.stem: json.loads(p.read_text()) for p in sorted(FOLDER.glob("*.json"))}
FAILS = " (it fails)"
REDO = " (I will edit it)"  # the same question as moved-appointments, with the recorded redo after it


class Replay:
    """A runtime (copilot/runtime.py) that answers with the recording of the question, else with call-099. A second
    message in a recording that has one ("Redo ...", an answer) gets the recorded second turn."""

    def __init__(self, calls) -> None:
        self.calls = calls
        self.last = "call-099"

    def _pick(self, prompt: str, first: bool) -> tuple[str, int]:
        turns = sum(p["part_kind"] == "user-prompt" for m in RECORDINGS[self.last] for p in m["parts"])
        if not first and turns > 1:
            return self.last, 2
        if prompt.endswith(REDO):
            return "redo-after-edit", 1
        asked = prompt.removesuffix(FAILS)
        named = [name for name, r in RECORDINGS.items() if r[0]["parts"][0]["content"] == asked]
        return (named or ["call-099"])[0], 1

    async def run(self, turn):
        self.last, number = self._pick(turn.prompt, first=not turn.history)
        self.calls.bad = {("sd_move", "before"): 2}
        if turn.prompt.endswith(FAILS):
            self.calls.bad[("sd_move", "after")] = 99
        self.now = replay_runtime(RECORDINGS[self.last], turn=number)
        async for event in self.now.run(turn):
            yield event

    async def answer(self, *args, **kw):
        return await self.now.answer(*args, **kw)


def stored_calls(agent_id: str) -> dict:
    """For each test caller the events of a stored call that went as it should."""
    with session_scope() as s:
        config = AgentConfig.from_dict(store.get_draft(s, agent_id).config)
        ids = s.exec(select(Call.id).where(Call.agent_id == agent_id).order_by(Call.id)).all()
        out = {}
        for seed in store.list_seeds(s, agent_id):
            good = (i for i in ids if not judge(spec_of(seed), config, config.rules, trace.load_trace(s, i)))
            if call_id := next(good, None):
                out[seed.id] = [e.model_copy() for e in store.call_events(s, call_id)]
        return out


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--port", type=int, required=True)
    port = args.parse_args().port
    os.environ["PROSPER_READERS"] = "0"  # no model here
    init_db()
    ensure_seeded()
    calls = fake_seed_calls(pytest.MonkeyPatch(), "clinic_scheduler")
    calls.live, calls.pace = stored_calls("clinic_scheduler"), float(os.environ.get("REPLAY_PACE", "0.03"))
    chats._runtime = Replay(calls)
    app = create_app()
    if dist := settings.frontend_dist():
        mount_frontend(app, dist)
    uvicorn.run(app, host="localhost", port=port, log_level="warning")


if __name__ == "__main__":
    main()
