#!/usr/bin/env bash
# The app on a scratch database with a copilot that replays recorded runs (backend/tests/replay_server.py), on
# REPLAY_PORT, with the older mock calls the recordings are about. No model and no key: the browser meets the real endpoints, stream, checks and apply.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
db="${TMPDIR:-/tmp}/prosper-replay-$REPLAY_PORT.db"
rm -f "$db"
cd "$here/../../backend"
exec env DEV=1 PROSPER_CALLS=old PROSPER_DB="$db" PROSPER_FRONTEND_DIST="${E2E_DIST:-$here/../dist}" uv run python -m tests.replay_server --port "$REPLAY_PORT"
