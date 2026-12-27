#
# python -m harness run [--agent X] [--scenario Y] [--version V] [--model M] [--runs N] [--caller-model C]
# python -m harness voice-smoke --agent X [--record-id R] [--wav caller.wav] [--url http://localhost:7860]
# python -m harness list
#
# Run from backend/ (`uv run --directory backend python -m harness ...`). Uses the DB at
# PROSPER_DB (default backend/data/prosper.db, seeded on first use) and the OpenAI key in
# backend/.env. Scenarios come from the DB's Scenario table (seeded from harness/personas/;
# `make seed` reloads the files). Evidence goes to backend/evidence/<run-id>/.
#

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.settings import CALLER_MODEL, load_env

from .run import load_scenarios, run_scenarios


def _scenarios(args):
    scenarios = load_scenarios(agent=args.agent, scenario=args.scenario)
    if not scenarios:
        sys.exit(f"No scenario matches agent={args.agent!r} scenario={args.scenario!r}. Try `python -m harness list`.")
    return scenarios


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m harness", description="Simulated calls against scenarios.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run scenarios as simulated text calls and write evidence.")
    p_run.add_argument("--agent", help="Only scenarios for this agent id.")
    p_run.add_argument("--scenario", "--persona", dest="scenario", help="Only this scenario id.")
    p_run.add_argument("--model", help="Agent model override (default: the agent's own model).")
    p_run.add_argument("--runs", type=_positive_int, default=1, help="Runs per scenario.")
    p_run.add_argument("--caller-model", default=CALLER_MODEL)
    p_run.add_argument("--version", type=int, help="Agent version (default: latest).")

    p_vs = sub.add_parser("voice-smoke", help="One real WebRTC call against a running backend (uses ElevenLabs).")
    p_vs.add_argument("--agent", required=True)
    p_vs.add_argument("--record-id")
    p_vs.add_argument("--version", type=int)
    p_vs.add_argument("--wav", help="Caller audio to play (default: silence).")
    p_vs.add_argument("--url", default="http://localhost:7860")
    p_vs.add_argument("--timeout", type=float, default=45.0)

    sub.add_parser("list", help="List scenarios.")

    args = parser.parse_args(argv)
    load_env()

    if args.cmd == "list":
        for p in load_scenarios():
            print(f"{p.id:32} {p.agent:24} {p.name}")
        return 0

    if args.cmd == "run":
        run_id, directory, rows = asyncio.run(
            run_scenarios(
                _scenarios(args),
                model=args.model,
                runs=args.runs,
                caller_model=args.caller_model,
                version=args.version,
            )
        )
        n_pass = sum(1 for r in rows if r["passed"])
        for r in rows:
            failed = [a["name"] for a in r.get("assertions", []) if not a["passed"]]
            status = "PASS" if r["passed"] else "FAIL"
            extra = (
                f" failed: {r.get('failed_check')} ({', '.join(failed)})"
                if failed
                else (f" error: {r['error']}" if r.get("error") else "")
            )
            print(
                f"{status} {r['scenario']} ({r.get('model')}) outcome={r.get('outcome')} end={r.get('end_step')}{extra}"
            )
        print(f"{n_pass}/{len(rows)} passed. Evidence: {directory}/report.md")
        return 0 if rows and n_pass == len(rows) else 1

    if args.cmd == "voice-smoke":
        from .voice_smoke import voice_smoke

        out = asyncio.run(
            voice_smoke(
                base_url=args.url,
                agent_id=args.agent,
                record_id=args.record_id,
                version=args.version,
                wav=args.wav,
                timeout_s=args.timeout,
            )
        )
        print(json.dumps(out, indent=2, default=str))
        return 0 if out["passed"] else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
