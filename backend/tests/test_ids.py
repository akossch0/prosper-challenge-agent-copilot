"""Stable step and transition ids, and the meta slot."""

import copy
import json
import re

from agent_builder import AgentConfig
from agent_builder.ids import all_ids
from tests.helpers import BACKEND, BASELINE_FILES, load, minimal

STEP_ID = re.compile(r"^step_[0-9a-f]{8}$")
TR_ID = re.compile(r"^tr_[0-9a-f]{8}$")


def test_missing_ids_are_assigned():
    cfg = AgentConfig.from_dict(minimal(global_edges=[{"function": "bail", "target": "b"}]))
    assert all(STEP_ID.match(n.id) for n in cfg.nodes)
    assert TR_ID.match(cfg.nodes[0].edges[0].id) and TR_ID.match(cfg.global_edges[0].id)
    ids = list(all_ids(cfg))
    assert len(ids) == len(set(ids)) == 4


def test_normalization_is_idempotent_and_deterministic():
    once = AgentConfig.from_dict(minimal()).to_dict()
    twice = AgentConfig.from_dict(once).to_dict()
    assert once == twice
    # Same id-less input, same ids (old drafts and example_flow.json read back stably).
    assert AgentConfig.from_dict(minimal()).to_dict() == once


def test_existing_ids_are_preserved():
    doc = minimal()
    doc["nodes"][0]["id"] = "my-step"
    doc["nodes"][0]["edges"][0]["id"] = "my-edge"
    cfg = AgentConfig.from_dict(doc)
    assert cfg.nodes[0].id == "my-step" and cfg.nodes[0].edges[0].id == "my-edge"
    assert STEP_ID.match(cfg.nodes[1].id)


def test_id_survives_rename():
    cfg = AgentConfig.from_dict(minimal()).to_dict()
    step_id = cfg["nodes"][1]["id"]
    cfg["nodes"][1]["name"] = "goodbye"
    cfg["nodes"][0]["edges"][0]["target"] = "goodbye"
    again = AgentConfig.from_dict(cfg)
    assert again.node("goodbye").id == step_id
    assert again.node_by_id(step_id).name == "goodbye"


def test_same_named_transitions_get_distinct_ids():
    doc = minimal()
    doc["nodes"][0]["edges"].append(copy.deepcopy(doc["nodes"][0]["edges"][0]))
    cfg = AgentConfig.from_dict(doc)
    a, b = cfg.nodes[0].edges
    assert a.id != b.id


def test_derived_id_collision_takes_the_next_free_one():
    plain = AgentConfig.from_dict(minimal())
    doc = minimal()
    doc["nodes"][0]["id"] = plain.nodes[1].id  # step a takes the id step b would derive
    cfg = AgentConfig.from_dict(doc)
    assert cfg.nodes[1].id != cfg.nodes[0].id and STEP_ID.match(cfg.nodes[1].id)


def test_meta_defaults_and_round_trips():
    cfg = AgentConfig.from_dict(minimal())
    assert cfg.meta == {} and cfg.nodes[0].meta == {} and cfg.nodes[0].edges[0].meta == {}
    doc = minimal(meta={"source": "guideline.md"})
    doc["nodes"][0]["meta"] = {"rationale": "greet first"}
    doc["nodes"][0]["edges"][0]["meta"] = {"sentence": 3}
    out = AgentConfig.from_dict(doc).to_dict()
    assert out["meta"] == {"source": "guideline.md"}
    assert out["nodes"][0]["meta"] == {"rationale": "greet first"}
    assert out["nodes"][0]["edges"][0]["meta"] == {"sentence": 3}


def test_example_flow_without_ids_still_loads():
    raw = load(BACKEND / "example_flow.json")
    assert "id" not in raw["nodes"][0]
    cfg = AgentConfig.from_dict(raw)
    assert all(n.id for n in cfg.nodes)


def test_baselines_commit_their_ids():
    for path in BASELINE_FILES:
        raw = json.loads(path.read_text())
        assert all(n.get("id") for n in raw["nodes"]), path.name
        assert all(e.get("id") for n in raw["nodes"] for e in n["edges"]), path.name
        assert all(e.get("id") for e in raw.get("global_edges", [])), path.name
        # Committed ids are already canonical: loading changes nothing.
        cfg = AgentConfig.from_dict(raw)
        assert [n["id"] for n in raw["nodes"]] == [n.id for n in cfg.nodes]


# ---- persistence: ids survive draft saves, versions and restores ---------------------------


def test_ids_persist_through_draft_version_restore(tmp_db):
    from app import db, store
    from app.models import Draft

    db.init_db()
    with db.session_scope() as s:
        agent = store.create_agent(s, minimal())
        agent_id = agent.id
        ids = [n["id"] for n in store.get_draft(s, agent_id).config["nodes"]]
        v1, created = store.create_version(s, agent_id)
        assert created and [n["id"] for n in v1.config["nodes"]] == ids
        # Saving the same agent without ids is the same agent: no new version.
        store.save_draft(s, agent_id, minimal())
        assert store.create_version(s, agent_id) == (v1, False)
        # Rename a step: the id stays, a new version keeps it, restore brings back the old name.
        cfg = store.draft_dict(store.get_draft(s, agent_id))["config"]
        cfg["nodes"][1]["name"] = "goodbye"
        cfg["nodes"][0]["edges"][0]["target"] = "goodbye"
        store.save_draft(s, agent_id, cfg)
        v2, created = store.create_version(s, agent_id)
        assert created and [n["id"] for n in v2.config["nodes"]] == ids
        restored = store.save_draft(s, agent_id, store.config_at(s, agent_id, 1))
        assert [(n["id"], n["name"]) for n in restored.config["nodes"]] == list(zip(ids, ["a", "b"]))
        # A row written before ids existed reads back with the same ids, and still dedupes
        # against an equal version (v1 is the latest of a fresh agent here).
        other = store.create_agent(s, minimal())
        store.create_version(s, other.id)
        legacy = s.get(Draft, other.id)
        legacy.config = minimal()
        s.add(legacy)
        s.flush()
        assert [n["id"] for n in store.draft_dict(legacy)["config"]["nodes"]] == ids
        assert store.create_version(s, other.id)[1] is False
