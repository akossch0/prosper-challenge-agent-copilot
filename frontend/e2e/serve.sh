#!/usr/bin/env bash
# The backend for the screenshot suite: a fresh scratch database (seeded with the baselines and the
# 600 older mock calls) and the built frontend (dist/, or E2E_DIST), on E2E_PORT. Never the dev database.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
db="${TMPDIR:-/tmp}/prosper-e2e-${E2E_PORT:-7895}.db"
rm -f "$db"
cd "$here/../../backend"
exec env DEV=1 PROSPER_TODAY=2026-12-22 PROSPER_CALLS=old PROSPER_DB="$db" PROSPER_FRONTEND_DIST="${E2E_DIST:-$here/../dist}" uv run python bot.py --port "${E2E_PORT:-7895}"
