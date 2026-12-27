"""The answers stay hidden: the mock calls' defect labels can't be reached through anything the copilot could use.
tests/test_copilot_labels.py covers its tools and its summary call by call; this covers the rest: every GET route, its
instructions and playbooks, what a turn sends, and the imports."""

import json
import re
from pathlib import Path

import pytest

import copilot
from app import store
from app.db import session_scope
from app.models import VersionNote
from app.server import create_app
from app.settings import CALL_SETS_DIR
from app.synthetic import synthetic_files
from copilot import context, judging, subagents
from copilot.skills import load_skills
from copilot.tools import Toolbox

AGENTS = ("clinic_scheduler", "claim_status_caller", "appointment_reminder")
BACKEND = Path(copilot.__file__).parents[1]


def _strings(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def defect_labels() -> set[str]:
    """What was planted in the mock calls: names, places, descriptions, notes."""
    out: set[str] = set()
    for path in synthetic_files():
        truth = json.loads(path.read_text())["truth"]
        for d in truth["defects"]:
            out |= {d["type"], d["description"], d.get("where") or ""}
        out.add(truth.get("notes") or "")
    return {" ".join(x.split()) for x in out if len(x) > 12}


def set_answers(call_id: str = "") -> set[str]:
    """What the readers found wrong in the demo set's calls, or in one of them."""
    answers = json.loads((CALL_SETS_DIR / "demo" / "hidden" / "answers.json").read_text())
    out: set[str] = set()
    for a in answers:
        if a["agent_mistake"] and call_id in ("", a["call_id"]):
            out |= {a["evidence"], *a["problems"]}
    return {" ".join(x.split()) for x in out if len(x) > 12}


@pytest.fixture(params=["old", "demo"])
def full(tmp_db, monkeypatch, request):
    """The app with all its mock calls: as it starts, and with the older ones."""
    from fastapi.testclient import TestClient

    monkeypatch.setenv("PROSPER_CALLS", request.param)

    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    monkeypatch.delenv("DEV", raising=False)
    with TestClient(create_app()) as client:
        yield client


def _found(labels: set[str], text: str) -> list[str]:
    flat = " ".join(text.split())
    return [x for x in labels if x in flat or json.dumps(x)[1:-1] in flat]


def test_no_api_route_serves_a_label(full):
    hidden = defect_labels() | set_answers()
    assert len(hidden) > 500 and len(set_answers()) > 20
    note = full.post("/api/agents/clinic_scheduler/notes", json={"title": "n", "text": "t"}).json()["id"]
    chat = full.post("/api/agents/clinic_scheduler/chats", json={}).json()["id"]
    scenario = full.get("/api/agents/clinic_scheduler/scenarios").json()[0]["id"]
    ids = {"note_id": note, "chat_id": chat, "sid": scenario, "number": "1", "ref": "1"}
    calls = {a: [c["id"] for c in full.get(f"/api/agents/{a}/calls").json()] for a in AGENTS}
    assert sum(map(len, calls.values())) in (600, 565)
    seen = 0
    paths = [p for p, methods in full.app.openapi()["paths"].items() if "get" in methods and not p.endswith("/stream")]
    assert len(paths) > 15
    for route in paths:
        for agent in AGENTS:
            fill = {**ids, "agent_id": agent}
            for call_id in calls[agent] if "{call_id}" in route else [""]:
                path = re.sub(r"\{(\w+)\}", lambda m: {**fill, "call_id": call_id}.get(m[1], "x"), route)  # noqa: B023
                r = full.get(path)
                seen += r.status_code == 200
                # One call's own labels are looked for in that call, all of them everywhere else.
                assert not _found(_labels_of(call_id) | set_answers(call_id) if call_id else hidden, r.text), path
    assert seen > 580


def _labels_of(call_id: str, _cache: dict = {}) -> set[str]:  # noqa: B006
    if not _cache:
        for path in synthetic_files():
            truth = json.loads(path.read_text())["truth"]
            mine = {truth.get("notes") or ""}
            for d in truth["defects"]:
                mine |= {d["type"], d["description"], d.get("where") or ""}
            _cache[path.stem] = {" ".join(x.split()) for x in mine if len(x) > 12}
    return _cache.get(call_id, set())


def test_a_label_would_be_found():
    """Or the tests here would prove nothing: a planted one is seen, as text and inside JSON."""
    path = next(p for p in synthetic_files() if p.stem == "clinic_scheduler-099")
    truth = json.loads(path.read_text())["truth"]
    assert _found(_labels_of("clinic_scheduler-099"), json.dumps({"call": truth["defects"]}))


def test_nothing_it_is_told_holds_an_answer(full):
    """Its instructions, playbooks, tool descriptions, and the callers it starts with."""
    hidden = defect_labels()
    texts = [s.text + s.description for s in load_skills().values()]
    texts += [subagents.INSTRUCTIONS, judging.READ, judging.CONFIRM, judging.SAME]
    for agent in AGENTS:
        with session_scope() as s:
            texts.append(context.instructions(s, agent))
            texts += [json.dumps({k: getattr(x, k) for k in store.SEED_FIELDS}) for x in store.list_seeds(s, agent)]
        texts += [f"{t.__name__} {t.__doc__}" for t in Toolbox(agent).tools()]
    for text in texts:
        assert not _found(hidden, text)


async def test_the_versions_it_reads_hold_no_answer_and_no_seeded_message(full):
    hidden = defect_labels() | set_answers()
    for agent in AGENTS:
        rows = full.get(f"/api/agents/{agent}/versions").json()
        texts = [(await Toolbox(agent).read_versions()).text]
        texts += [(await Toolbox(agent).read_versions(v["number"])).text for v in rows]
        with session_scope() as s:
            seeded = {v["message"] for v in rows if s.get(VersionNote, store.get_version(s, agent, v["number"]).id)}
        for text in texts:
            assert not _found(hidden | seeded, text)
        assert len(texts) == len(rows) + 1


def test_no_tool_reads_files_or_runs_commands(full):
    """The day it gets a shell, what that shell can see has to be checked too."""
    names = {t.__name__ for t in Toolbox("clinic_scheduler").tools()}
    assert not [n for n in names if re.search(r"shell|bash|python|file|exec|sql|http|fetch", n)], (
        "a new tool can reach files: check that data/ and the database stay out of it"
    )
