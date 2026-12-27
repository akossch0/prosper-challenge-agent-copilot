#
# Every setting in one place: paths, environment variables, model defaults.
#
# Environment values are functions, read when asked: tests set them per test, and
# backend/.env is loaded after the app's modules are imported. The table of variables is
# in backend/.env.example.
#

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

# ---- paths ----------------------------------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"
DEFAULT_DB_PATH = BACKEND_DIR / "data" / "prosper.db"
BASELINES_DIR = BACKEND_DIR / "baselines"
SCENARIOS_DIR = BACKEND_DIR / "harness" / "personas"
SEEDS_DIR = BACKEND_DIR / "harness" / "seeds"
EVIDENCE_DIR = BACKEND_DIR / "evidence"
SYNTHETIC_DIR = REPO_DIR / "data" / "synthetic-calls"
CALL_SETS_DIR = REPO_DIR / "data" / "call-sets"
# The agent a start request without agent_id runs (the starter's behavior).
EXAMPLE_FLOW = BACKEND_DIR / "example_flow.json"

# ---- models ---------------------------------------------------------------------------
# The voice agent's own default is agent_builder.schema.DEFAULT_MODEL (part of the document).

CALLER_MODEL = "gpt-6-luna"  # plays the caller in simulated calls
SEED_CALLER_MODEL = "gpt-6.1-terra"  # plays the caller when a change is tested (harness/seeds.py)
JUDGE_MODEL = "gpt-6-luna"  # decides whether a collected value was said in the call
SUBAGENT_MODEL = "openai:gpt-6.1-terra"  # the copilot's subagents and the readers of test calls, at low effort

# ---- environment ----------------------------------------------------------------------


def load_env() -> None:
    """Load backend/.env (API keys) without printing anything.

    override=True: the project's .env wins over a key exported in the shell.
    """
    from dotenv import load_dotenv

    load_dotenv(ENV_FILE, override=True)


def dev() -> bool:
    """DEV=1: the /api/dev routes answer, and startup warns about stale seed data."""
    return os.environ.get("DEV") == "1"


def db_path() -> Path:
    raw = os.environ.get("PROSPER_DB")
    return Path(raw).expanduser().resolve() if raw else DEFAULT_DB_PATH


def synthetic_enabled() -> bool:
    """Seeding imports the mock production calls unless PROSPER_SYNTHETIC=0."""
    return os.environ.get("PROSPER_SYNTHETIC", "1") != "0"


def call_set() -> Optional[Path]:
    """The set in data/call-sets/ the clinic scheduler is seeded with, its versions and its calls: the demo's, or
    PROSPER_CALLS=<set>. None with PROSPER_CALLS=old: its one version and the 200 older calls that a model wrote."""
    name = os.environ.get("PROSPER_CALLS") or "demo"
    return CALL_SETS_DIR / name if name != "old" and synthetic_enabled() else None


def provenance_enabled() -> bool:
    """Scenario runs ask an LLM about collected values the cheap check cannot place, unless PROSPER_PROVENANCE=0."""
    return os.environ.get("PROSPER_PROVENANCE", "1") != "0"


def readers_enabled() -> bool:
    """Test calls are read by a model besides the checks in code, unless PROSPER_READERS=0."""
    return os.environ.get("PROSPER_READERS", "1") != "0"


def voice_fast() -> bool:
    """Spoken calls use OpenAI's fast mode, unless PROSPER_VOICE_FAST=0. Everything else runs at normal speed."""
    return os.environ.get("PROSPER_VOICE_FAST", "1") != "0"


def text_idle_s() -> float:
    """A typed text call ends after this long without a message."""
    return float(os.environ.get("PROSPER_TEXT_IDLE_S", "300"))


def frontend_dist() -> Optional[Path]:
    """The built frontend to serve at /, when PROSPER_FRONTEND_DIST points at one."""
    raw = os.environ.get("PROSPER_FRONTEND_DIST")
    return Path(raw) if raw and (Path(raw) / "index.html").exists() else None


def openai_api_key() -> Optional[str]:
    return os.environ.get("OPENAI_API_KEY")


def elevenlabs_api_key() -> str:
    return os.environ["ELEVENLABS_API_KEY"]
