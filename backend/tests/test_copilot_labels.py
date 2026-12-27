"""The mock calls carry answer labels: the defects each was generated with (CallTruth). Nothing the
copilot can read may contain them, or anything else about how the calls were made."""

import json
import re
from pathlib import Path

import pytest
from sqlmodel import select

import copilot
from agent_builder.schema import AgentConfig
from app import store
from app.db import init_db, session_scope
from app.models import CallTruth
from app.seed import seed_baselines
from app.synthetic import import_synthetic_calls, synthetic_files
from copilot import context, findings, gate, judging, proposals, subagents
from copilot.runtime import Usage
from copilot.tools import Toolbox
from harness.seeds import SeedSpec, spec_of

AGENTS = ("clinic_scheduler", "claim_status_caller", "appointment_reminder")


@pytest.fixture
def all_calls(tmp_db, monkeypatch):
    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    init_db()
    with session_scope() as s:
        seed_baselines(s)
        import_synthetic_calls(s)


def _strings(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def labels() -> dict[str, set[str]]:
    """call id -> what must never show: defect names, their descriptions, the generator's notes, the caller's script."""
    out = {}
    for path in synthetic_files():
        doc = json.loads(path.read_text())
        truth = doc["truth"]
        found = {d["type"] for d in truth["defects"]} | {d["description"] for d in truth["defects"]}
        found |= {d["where"] for d in truth["defects"] if d.get("where")}
        found |= {truth.get("notes") or "", doc["call"].get("persona") or ""}
        found |= {s for s in _strings(truth.get("case_spec")) if len(s) > 40}
        out[doc["call"]["id"]] = {" ".join(x.split()) for x in found if len(x) > 12}
    return out


async def test_no_tool_or_summary_shows_a_label(all_calls):
    hidden = labels()
    assert len(hidden) > 50 and sum(map(len, hidden.values())) > 2 * len(hidden)
    names = {x for xs in hidden.values() for x in xs if re.fullmatch(r"[a-z_]+", x)}
    assert names
    for agent_id in AGENTS:
        box = Toolbox(agent_id)
        shared = []
        with session_scope() as s:
            ids = [c["id"] for c in store.list_calls(s, agent_id)]
            shared.append(context.instructions(s, agent_id))
            findings.check_calls(s, agent_id)
            shared += [findings.in_words(s, f) for f in findings.list_for(s, agent_id)]
        shared.append((await box.read_numbers()).text)
        shared.append((await box.search_calls()).text)
        everywhere = " ".join(" ".join(shared).split())
        assert ids
        for call_id in ids:
            result = await box.read_call(call_id)
            text = " ".join(f"{result.text} {result.summary}".split())
            assert text.count("agent:") > 0
            for label in hidden[call_id] | names:
                assert label not in text, (call_id, label)
                assert label not in everywhere, label


class Listening:
    """In place of a model: keeps all it is told, and what its tools can show."""

    def __init__(self):
        self.told: list[str] = []

    async def answer(self, model, instructions, prompt, shape, *, effort="medium", tools=(), spent=None):
        self.told += [instructions, prompt, *(f"{t.__name__} {t.__doc__}" for t in tools)]
        made = {
            judging.Reading: {"problems": [{"line": 1, "serious": True, "what": "It went wrong."}]},
            judging.Verdicts: {"verdicts": [{"why": "", "holds": True}]},
            judging.Groups: {"groups": []},
        }
        return shape(**made.get(shape, {"label": "Read", "found": "Nothing."})), Usage()


async def test_no_subagent_or_reader_is_told_a_label(all_calls, monkeypatch):
    hidden = labels()
    names = {x for xs in hidden.values() for x in xs if re.fullmatch(r"[a-z_]+", x)}
    monkeypatch.setenv("PROSPER_READERS", "1")
    for agent_id in AGENTS:
        with session_scope() as s:
            ids = [c["id"] for c in store.list_calls(s, agent_id) if c["id"] in hidden][:24]
            config = AgentConfig.from_dict(store.get_draft(s, agent_id).config)
            seeds = store.list_seeds(s, agent_id)
            spec = spec_of(seeds[0]) if seeds else SeedSpec(name="A", goal="Wants help.")
        assert len(ids) == 24
        for call_id in ids:
            heard = Listening()
            monkeypatch.setattr(judging, "_runtime", heard)
            asked = [subagents.SubagentTask(title="A call", task="Did it go well?", call=call_id.rsplit("-", 1)[1])]
            out = await Toolbox(agent_id, runtime=heard).ask_subagents("Reading 1 call", "Read 1 call", asked)
            assert "Nothing." in out.text
            assert (await judging.judge_call(call_id, spec, config, config.rules)).read
            assert len(heard.told) > 6
            text = " ".join(" ".join(heard.told).split())
            for label in hidden[call_id] | names:
                assert label not in text, (call_id, label)


async def test_searching_for_a_label_finds_nothing(all_calls):
    box = Toolbox("clinic_scheduler")
    for word in ("defect", "case_spec"):
        assert (await box.search_calls(said=word)).text.startswith("0 of ")


def test_the_copilot_never_touches_the_labels_table():
    """Not by name anywhere in its code or playbooks, nor in what a proposal or the gate stores."""
    for path in Path(copilot.__file__).parent.rglob("*"):
        if path.suffix in (".py", ".md", ".json"):
            code = "\n".join(line for line in path.read_text().splitlines() if not line.lstrip().startswith("#"))
            assert not re.search(r"CallTruth|call_truth|calltruth|\btruth\b|synthetic", code), path.name
    assert not hasattr(gate, "CallTruth") and not hasattr(proposals, "CallTruth")


def test_the_labels_are_there_to_be_leaked(all_calls):
    """Or the tests above would prove nothing."""
    with session_scope() as s:
        assert any("defects" in row.truth for row in s.exec(select(CallTruth)).all())
