#
# The copilot from the command line, for proving it without a UI. Run from backend/:
#
#   python -m copilot ask "Look at call 099" --agent clinic_scheduler [--chat ID] [--model M] [--out DIR]
#   python -m copilot ask "Build this agent." --new incoming --notes ../data/clinic-notes/cedar-grove/*.txt
#   python -m copilot test PROPOSAL_ID                  # the test calls, about ten
#   python -m copilot apply PROPOSAL_ID [--no-keep]     # says what it accepts, and applies
#
# `ask` prints the turn as it happens and, with --test, runs the test calls of what was proposed. It writes to
# --out (default backend/evidence/copilot-<time>/): transcript.md to read, proposals.json with every
# number, recording.json, which tests can replay (tests/replay.py).
#
# Uses PROSPER_DB like everything else, and OpenAI: about $0.15 a turn and $0.02 per simulated
# call, so about $1 for a fix with its gate.
#

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

from loguru import logger

from agent_builder.schema import AgentConfig
from app import store, tasks
from app.db import session_scope
from app.seed import ensure_seeded
from app.settings import EVIDENCE_DIR, load_env

from . import chats, gate, proposals, stream
from .pydantic_runtime import CONTEXT


async def ask(args: argparse.Namespace) -> int:
    if args.new:
        with session_scope() as s:
            args.agent = store.create_agent(s, AgentConfig(name="Untitled agent", direction=args.new)).id
    chat_id = args.chat or chats.create(args.agent, model=args.model)["id"]
    out = Path(args.out or EVIDENCE_DIR / f"copilot-{time.strftime('%Y%m%d-%H%M%S')}")
    out.mkdir(parents=True, exist_ok=True)
    with session_scope() as s:
        agent_id = chats.get(s, chat_id).agent_id
    started = time.monotonic()
    printer = asyncio.create_task(_print(agent_id, chat_id))
    await asyncio.sleep(0)
    with session_scope() as s:
        notes = [store.add_note(s, agent_id, title=p.stem, text=p.read_text()).id for p in args.notes]
    chats.send(chat_id, args.text, proposal_id=args.about, note_ids=notes)
    await _wait("copilot")
    turn_s = time.monotonic() - started
    if args.test:
        await _test(agent_id, chat_id)
    await asyncio.sleep(0.1)
    printer.cancel()
    detail = chats.detail(chat_id)
    with session_scope() as s:
        history = chats.get(s, chat_id).history
        rows = [proposals.as_dict(s, p, full=True) for p in proposals.list_for(s, agent_id, chat_id=chat_id)]
    (out / "transcript.md").write_text(transcript(detail, rows))
    (out / "proposals.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    (out / "recording.json").write_text(json.dumps(recording(history), indent=1, ensure_ascii=False))
    chat = detail["chat"]
    print(f"\n\nchat {chat_id}: {chat['run']['status']}, turn {turn_s:.0f} s, {chat['run']['tool_calls']} tool calls")
    print(f"usage: {json.dumps(chat['usage'])}\nsaved in {out}")
    return 0 if chat["run"]["status"] == "done" else 1


async def _test(agent_id: str, chat_id: str) -> None:
    with session_scope() as s:
        rows = [proposals.as_dict(s, p) for p in proposals.list_for(s, agent_id, chat_id=chat_id)]
    for p in rows:
        if p["state"] == "ready" and p["estimate"]:
            print(f"\n... test calls for '{p['title']}': {p['estimate']}")
            gate.start(p["id"])
    await _wait("gate")


async def test(args: argparse.Namespace) -> int:
    print(gate.shown(args.proposal)["estimate"])
    gate.start(args.proposal)
    await _wait("gate")
    print("\n".join(_proposal(gate.shown(args.proposal))))
    return 0


def recording(history: list[dict]) -> list[dict]:
    """The turn's messages without the model's (encrypted) reasoning and the summary sent with each request."""

    def part(p: dict) -> dict:
        return {**p, "content": p["content"].split(CONTEXT)[0]} if p["part_kind"] == "user-prompt" else p

    return [
        {"kind": m["kind"], "parts": [part(p) for p in m["parts"] if p["part_kind"] != "thinking"]} for m in history
    ]


async def _wait(kind: str) -> None:
    while tasks.running(kind):
        await asyncio.wait(tasks.running(kind))


async def _print(agent_id: str, chat_id: str) -> None:
    states: dict[str, str] = {}
    async for e in stream.subscribe(agent_id):
        if e["type"] == "item.delta":
            print(e["text"], end="", flush=True)
        elif e["type"] == "item.completed" and e["item"]["type"] == "tool":
            item = e["item"]
            print(f"\n  {'·' if item['status'] == 'ok' else '✗'} {item['title']}: {item['summary']}", flush=True)
        elif e["type"] == "item.completed":
            print("" if e["item"]["type"] == "text" else f"\n[{e['item']['type']}] {e['item']['text']}", flush=True)
        elif e["type"] == "proposal.updated" and states.get(e["proposal"]["id"]) != e["proposal"]["state"]:
            p = e["proposal"]
            states[p["id"]] = p["state"]
            print(f"\n  [{p['kind']} proposal {p['id']}] {p['state']}: {p['title']}", flush=True)


def transcript(detail: dict, rows: list[dict]) -> str:
    chat = detail["chat"]
    lines = [f"# {chat['title']}", "", f"{chat['agent_id']}, {chat['model']}. Usage: `{json.dumps(chat['usage'])}`", ""]
    for item in detail["items"]:
        if item["type"] == "user":
            lines += [f"**Engineer:** {item['text']}", ""]
        elif item["type"] == "text":
            lines += [item["text"], ""]
        elif item["type"] == "tool":
            mark = "" if item["status"] == "ok" else " (failed)"
            lines += [f"- *{item['title']}*{mark}: {item['summary']}", ""]
        else:
            lines += [f"> {item['text']}", ""]
    for p in reversed(rows):
        lines += _proposal(p)
    return "\n".join(lines) + "\n"


def _proposal(p: dict) -> list[str]:
    g = p["gate"] or {}
    free = f"Graph check {g.get('graph')}, test calls {(g.get('calls') or '').replace('_', ' ')}"
    lines = [f"## Proposal: {p['title']} ({p['kind']}, {p['state']})", "", p["effect"], ""]
    lines += [f"Trade-off: {p['trade_off']}", "", *(f"- {line}" for line in p["op_lines"]), ""]
    lines += [f"Evidence: {e['call_id']} line {e['seq']}: {e['note']}" for e in p["evidence"]] + [""]
    lines += [f"Failed ({r['from']}): {r['text']}" for r in g.get("reasons", [])]
    for r in g.get("rules", []):
        lines.append(
            f"- Rule{' (target)' if r['target'] else ''} {r['text']} {(r['before'] or {}).get('status', 'new')} -> {r['after']['status']}"
        )
    for r in g.get("stored_calls", []):
        lines.append(
            f"- Stored calls for {r['rule_id']}: {r['violated']} of {r['triggered']} broke it: {', '.join(r['call_ids'])}"
        )
    for x in g.get("seeds", []):
        sides = [
            f"{y['passed']} of {y['runs']} {name}" for name, y in (("before", x["before"]), ("after", x["after"])) if y
        ]
        why = dict.fromkeys(f for y in (x["before"], x["after"]) if y for f in y["failed_checks"])
        mark = " (target)" if x["target"] else ""
        lines.append(
            f"- Caller{mark} {x['name']}: {', '.join(sides) or 'not reached'}, {x['verdict']}. {'; '.join(why)}"
        )
    return [*lines, "", f"{free}, cost ${g.get('cost_usd') or 0:.2f}. Estimate: {p['estimate']}", ""]


def apply(args: argparse.Namespace) -> int:
    """What the Apply button does, by a person who sees here what they accept."""
    with session_scope() as s:
        try:
            shown = proposals.as_dict(s, proposals.get(s, args.proposal))
            accept = proposals.to_accept(shown) if shown["gate"] else []
            _, put, applied = proposals.apply(s, args.proposal, keep=not args.no_keep, accept=accept)
        except (proposals.ProposalError, store.StaleDraft, store.NotFound) as e:
            print(f"Not applied. {e}")
            return 1
        for what in accept:
            print(f"Accepted: {proposals.ACCEPT_WORDS[what]}")
        print(f"Applied {', '.join(p.title for p in applied)}. The draft is at revision {put.draft.revision}.")
        print(f"Made version {put.version.number}." if put.version else put.skipped)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m copilot")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ask", help="Send the copilot a message and wait for its proposals to be checked.")
    p.add_argument("text")
    p.add_argument("--agent", default="clinic_scheduler")
    p.add_argument("--chat", help="Go on in this chat.")
    p.add_argument("--new", choices=["incoming", "outgoing"], help="Start from a new, empty agent.")
    p.add_argument("--notes", nargs="*", type=Path, default=[], help="Text files to attach as raw notes.")
    p.add_argument("--about", metavar="PROPOSAL", help="The proposal to redo or try again.")
    p.add_argument("--model", choices=[m["id"] for m in chats.MODELS["models"]])
    p.add_argument("--out", help="Where to write the transcript.")
    p.add_argument("--test", action="store_true", help="Run the test calls of what it proposes.")
    p = sub.add_parser("apply", help="Apply a proposal to the draft.")
    p.add_argument("proposal")
    p.add_argument("--no-keep", action="store_true", help="Leave out its check and its callers.")
    p = sub.add_parser("test", help="Run the test calls of a proposal.")
    p.add_argument("proposal")
    args = parser.parse_args()
    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    load_env()
    ensure_seeded()
    return apply(args) if args.cmd == "apply" else asyncio.run({"ask": ask, "test": test}[args.cmd](args))


if __name__ == "__main__":
    sys.exit(main())
