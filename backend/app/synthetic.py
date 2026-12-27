#
# Import the synthetic "production" calls (data/synthetic-calls/<baseline>/*.json)
# as Call, Turn and Event rows with
# source = "mock_production". Each file's hidden "truth" block (the defects the
# call was generated with) goes to its own table, CallTruth, which no API route serves, so
# the UI never sees it.
#
# A call set (data/call-sets/<name>/) comes with the agent versions its calls ran on.
# Its answers and callers are in a folder of their own, and go to CallTruth too.
#

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from sqlmodel import Session, select

from . import store
from .models import Agent, AgentVersion, Call, CallTruth, Event, Turn
from .settings import SYNTHETIC_DIR, call_set, synthetic_enabled


def _dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _transition_ids(config: dict) -> dict[tuple[Optional[str], str], str]:
    """(step name or None for a global, function) -> transition id, from a stored version."""
    ids: dict[tuple[Optional[str], str], str] = {}
    for node in config.get("nodes", []):
        for edge in node.get("edges", []):
            if edge.get("id"):
                ids[(node["name"], edge["function"])] = edge["id"]
    for edge in config.get("global_edges", []):
        if edge.get("id"):
            ids[(None, edge["function"])] = edge["id"]
    return ids


def interleave(events: list[dict], turns: list[dict]) -> list[dict]:
    """One event stream the way a real call records it: every spoken line is also a `turn` event
    ({turn_seq, role, text}), placed among the other events by time, and the stream renumbered from 1.
    At the same instant, the other event comes first (a step is entered before its line is spoken).
    Each item is {type, step, data, at} with `at` a datetime."""
    rows = [(e["at"], 0, i, e) for i, e in enumerate(events)]
    rows += [
        (
            t["at"],
            1,
            i,
            {
                "type": "turn",
                "step": t.get("step"),
                "data": {"turn_seq": t["seq"], "role": t["role"], "text": t["text"]},
                "at": t["at"],
            },
        )
        for i, t in enumerate(turns)
    ]
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [{**r[3], "seq": n} for n, r in enumerate(rows, start=1)]


def synthetic_files(root: Path = SYNTHETIC_DIR) -> list[Path]:
    return sorted(p for p in root.glob("*/*.json") if not p.parent.name.startswith("_"))


def import_synthetic_calls(session: Session, root: Path = SYNTHETIC_DIR) -> int:
    """Insert every synthetic call whose agent and version exist and that is not already
    stored. Returns the number of calls inserted."""
    if not synthetic_enabled():
        return 0
    chosen = call_set() if root == SYNTHETIC_DIR else None
    if chosen and not _has_versions(session, chosen):
        chosen = None  # an agent that was seeded without the set: its calls ran on other versions
    count = import_call_set(session, chosen) if chosen else 0
    instead = set_agent(chosen) if chosen else None
    id_maps: dict[tuple[str, int], dict] = {}
    for path in synthetic_files(root):
        doc = json.loads(path.read_text())
        if doc["call"]["agent"] == instead:
            continue
        doc["call"]["meta"] = {"made_by": "written by a model", **(doc["call"].get("meta") or {})}
        count += _insert(session, doc, id_maps)
    session.flush()
    return count


# ---- call sets ---------------------------------------------------------------------------------


def set_agent(folder: Path) -> str:
    return json.loads((folder / "config.json").read_text())["agent"]


def set_versions(folder: Path) -> list[dict]:
    """The agent's versions the set ran on, oldest first."""
    files = sorted((folder / "versions").glob("v*.json"), key=lambda p: int(p.stem[1:]))
    return [json.loads(p.read_text()) for p in files]


def _has_versions(session: Session, folder: Path) -> bool:
    stored = session.exec(
        select(AgentVersion.config).where(AgentVersion.agent_id == set_agent(folder)).order_by(AgentVersion.number)
    ).all()
    wanted = set_versions(folder)
    return [store.canonical(c) for c in stored[: len(wanted)]] == [store.canonical(c) for c in wanted]


def create_set_agent(session: Session, folder: Path) -> Agent:
    """The set's agent with its versions 1 to n, each with why it was made, and the last one as the draft."""
    first, *later = set_versions(folder)
    agent = store.create_agent(session, first, agent_id=set_agent(folder))
    store.create_version(session, agent.id)
    for config in later:
        store.save_draft(session, agent.id, config)
        store.create_version(session, agent.id)
    began = _first_calls(folder)
    for made in json.loads((folder / "config.json").read_text())["versions"]:
        version = store.get_version(session, agent.id, made["number"])
        store.set_seeded_note(session, version, made["why"])
        version.created_at = min(version.created_at, began.get(version.number, version.created_at))
        session.add(version)
    session.flush()
    return agent


def _first_calls(folder: Path) -> dict[int, datetime]:
    """When each version took its first call: it is as old as that, not as the database."""
    began: dict[int, datetime] = {}
    for file in (folder / "calls").glob("*.json"):
        call = json.loads(file.read_text())["call"]
        at, number = _dt(call["started_at"]), int(call["version_number"])
        began[number] = min(at, began.get(number, at))
    return began


def import_call_set(session: Session, folder: Path) -> int:
    """The set's calls. What went wrong in them, and who really called, goes to CallTruth only."""
    path = folder / "hidden" / "answers.json"
    answers = {a["call_id"]: a for a in json.loads(path.read_text())} if path.exists() else {}
    id_maps: dict[tuple[str, int], dict] = {}
    count = 0
    for file in sorted((folder / "calls").glob("*.json")):
        doc = json.loads(file.read_text())
        doc["truth"] = {"answer": answers.get(file.stem), **json.loads((folder / "hidden" / file.name).read_text())}
        count += _insert(session, doc, id_maps)
    session.flush()
    return count


def _insert(session: Session, doc: dict, id_maps: dict[tuple[str, int], dict]) -> int:
    """One call with its turns, events and hidden truth. 0 when it is stored already or its agent is gone."""
    c = doc["call"]
    agent_id, number = c["agent"], int(c.get("version_number") or 1)
    if session.get(Call, c["id"]) is not None or session.get(Agent, agent_id) is None:
        return 0
    key = (agent_id, number)
    if key not in id_maps:
        version = session.exec(
            select(AgentVersion).where(AgentVersion.agent_id == agent_id, AgentVersion.number == number)
        ).first()
        id_maps[key] = _transition_ids(version.config) if version is not None else {}
    tids = id_maps[key]

    side_effects: list[dict[str, Any]] = []
    events: list[dict] = []
    for e in sorted(doc.get("events", []), key=lambda x: x["seq"]):
        data = dict(e.get("data") or {})
        if e["type"] == "transition" and not data.get("transition_id"):
            owner = None if data.get("global") else data.get("from")
            data["transition_id"] = tids.get((owner, data.get("function")))
        if e["type"] == "side_effect":
            side_effects.append({"step": e.get("step"), **data})
        events.append({"type": e["type"], "step": e.get("step"), "data": data, "at": _dt(e["at"])})
    turns = [{**t, "at": _dt(t["at"])} for t in sorted(doc.get("turns", []), key=lambda x: x["seq"])]
    # Like a real call, every spoken line is also a turn event, in time order with the rest.
    for m in interleave(events, turns):
        session.add(Event(call_id=c["id"], seq=m["seq"], type=m["type"], step=m["step"], data=m["data"], at=m["at"]))
    for t in doc.get("turns", []):
        session.add(
            Turn(call_id=c["id"], seq=t["seq"], role=t["role"], text=t["text"], step=t.get("step"), at=_dt(t["at"]))
        )
    meta = dict(c.get("meta") or {})
    meta.setdefault("mode", meta.get("channel", "voice"))
    if side_effects:
        meta["side_effects"] = side_effects
    session.add(
        Call(
            id=c["id"],
            agent_id=agent_id,
            version_number=number,
            source="mock_production",
            inputs=c.get("inputs") or {},
            model=c.get("model"),
            started_at=_dt(c["started_at"]),
            ended_at=_dt(c.get("ended_at")),
            duration_s=c.get("duration_s"),
            outcome=c.get("outcome"),
            end_step=c.get("end_step"),
            collected=c.get("collected") or {},
            persona=c.get("persona"),
            meta=meta,
        )
    )
    if doc.get("truth") is not None:
        session.add(CallTruth(call_id=c["id"], truth=doc["truth"]))
    return 1
