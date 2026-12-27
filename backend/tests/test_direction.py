"""Incoming vs outgoing agents: the `direction` field, its warning, the seeds and creation."""

import pytest
from pydantic import ValidationError

from agent_builder.schema import AgentConfig
from tests.helpers import minimal


def test_direction_defaults_to_incoming_and_round_trips():
    cfg = AgentConfig.from_dict(minimal())
    assert cfg.direction == "incoming"
    out = AgentConfig.from_dict({**minimal(), "direction": "outgoing"}).to_dict()
    assert out["direction"] == "outgoing"
    with pytest.raises(ValidationError):
        AgentConfig.from_dict({**minimal(), "direction": "sideways"})


def test_seeded_directions(client):
    want = {"clinic_scheduler": "incoming", "claim_status_caller": "outgoing", "appointment_reminder": "outgoing"}
    for agent_id, direction in want.items():
        assert client.get(f"/api/agents/{agent_id}").json()["draft"]["config"]["direction"] == direction
        assert client.get(f"/api/agents/{agent_id}/json").json()["direction"] == direction


def test_blank_picks_direction_duplicate_and_import_keep_it(client):
    r = client.post("/api/agents", json={"mode": "blank", "name": "Caller", "direction": "outgoing"})
    assert r.status_code == 201 and r.json()["draft"]["config"]["direction"] == "outgoing"
    r = client.post("/api/agents", json={"mode": "blank", "name": "Desk"})
    assert r.json()["draft"]["config"]["direction"] == "incoming"
    assert client.post("/api/agents", json={"mode": "blank", "direction": "both"}).status_code == 422
    # Duplicate keeps the source's direction, whatever the body says.
    r = client.post(
        "/api/agents", json={"mode": "duplicate", "from_agent_id": "appointment_reminder", "direction": "incoming"}
    )
    assert r.json()["draft"]["config"]["direction"] == "outgoing"
    r = client.post("/api/agents", json={"mode": "import", "config": {**minimal(name="Out"), "direction": "outgoing"}})
    assert r.json()["draft"]["config"]["direction"] == "outgoing"
