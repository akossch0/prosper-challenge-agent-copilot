"""Seeds: simulated callers on an agent that need not be saved, judged by code."""

import asyncio

import pytest
from pydantic import ValidationError

from agent_builder.schema import AgentConfig, Rule
from app import costs, store, text_session, trace
from app.db import session_scope
from app.launch import LaunchError, prepare_call
from app.models import SeedRun
from harness import runner, seeds
from harness.caller import CallerLine
from harness.scenarios import fill
from harness.seeds import SeedSpec, brief, judge, run_seed, seed_hash, with_appointment
from mocks.dataset import get_record, new_dataset, spoken_time
from tests.helpers import TODAY, fake_llm

CLINIC = "clinic_scheduler"
CONFIRM, TRANSFER = "step_d0c4047c", "step_34420cf5"


def spec(**kw) -> SeedSpec:
    return SeedSpec.model_validate({"name": "N", "caller": "Dana, calm.", "goal": "Book.", **kw})


@pytest.fixture
def config(client) -> AgentConfig:
    return AgentConfig.from_dict(client.get(f"/api/agents/{CLINIC}").json()["draft"]["config"])


@pytest.fixture
def fake_call(monkeypatch):
    """Calls with no network: the agent says one line, the caller answers once and hangs up."""

    async def next_line(self, turns):
        said = sum(1 for t in turns if t["role"] == "caller")
        return CallerLine("Hello, it's Dana.", False, "") if said == 0 else CallerLine("", True, "")

    monkeypatch.setattr(text_session, "create_llm", fake_llm([]))
    monkeypatch.setattr(runner.CallerSimulator, "next_line", next_line)
    monkeypatch.setattr(runner, "DEFAULT_GRACE_S", 0.05)
    monkeypatch.setattr(runner.RunOptions, "grace_s", 0.05)


# ---- judging -----------------------------------------------------------------------------


def call(outcome="completed", end_step="confirm", effects=(), events=(), path=()):
    return {
        "outcome": outcome,
        "end_step": end_step,
        "side_effects": [{"kind": k} for k in effects],
        "events": list(events),
        "path": list(path),
        "errors": ["boom"] if outcome == "error" else [],
    }


def test_judge_says_what_went_wrong(config):
    booked = spec(expect={"end_steps": [CONFIRM], "side_effects": {"appointment_booked": 1}})
    assert judge(booked, config, [], call(effects=["appointment_booked"])) == []
    assert judge(booked, config, [], call(end_step="transfer", effects=["appointment_booked"])) == [
        "ended in transfer, expected to end in confirm"
    ]
    assert judge(booked, config, [], call("hung_up", "pick_slot")) == [
        "the caller hung up in pick_slot, expected to end in confirm",
        "0 appointments were booked, expected 1",
    ]
    move = spec(expect={"side_effects": {"appointment_booked": 1, "appointment_cancelled": 1}})
    assert judge(move, config, [], call(effects=["appointment_booked"])) == [
        "the old appointment is still there, so the caller now has two"
    ]
    assert judge(move, config, [], call(effects=["appointment_cancelled"])) == [
        "0 appointments were booked, expected 1"
    ]
    assert judge(spec(), config, [], call("max_turns", "pick_slot")) == [
        "was still going in pick_slot when it ran out of turns"
    ]
    assert judge(spec(), config, [], call("error", "pick_slot")) == ["the call broke: boom"]


def test_a_step_that_no_longer_ends_the_call_was_still_reached(config):
    """An agent that asks "anything else?" after the confirmation, as the call set's agents do."""
    booked = spec(expect={"end_steps": [CONFIRM], "side_effects": {"appointment_booked": 1}})
    next(n for n in config.nodes if n.id == CONFIRM).end = False
    done = {"effects": ["appointment_booked"], "path": ["pick_slot", "confirm", "goodbye"]}
    assert judge(booked, config, [], call(end_step="goodbye", **done)) == []
    assert judge(booked, config, [], call("hung_up", "confirm", **done)) == []
    assert judge(booked, config, [], call("hung_up", "pick_slot", **{**done, "path": ["pick_slot"]})) == [
        "the caller hung up in pick_slot, expected to end in confirm"
    ]


def test_judge_applies_the_rules(config):
    rule = Rule.model_validate(
        {
            "text": "No bookings.",
            "type": "max_retries",
            "a": [{"kind": "side_effect", "ref": "appointment_booked"}],
            "max": 0,
        }
    )
    events = [{"type": "prosper.side_effect", "seq": 1, "step": "pick_slot", "kind": "appointment_booked"}]
    assert judge(spec(), config, [rule], call(events=events)) == ["broke the rule 'No bookings.'"]
    assert judge(spec(), config, [rule], call()) == []


def test_a_misspelled_expectation_is_refused():
    for expect in ({"end_step": [CONFIRM]}, {"side_effects": {"booked": 1}}):
        with pytest.raises(ValidationError):
            spec(expect=expect)


def test_the_brief_holds_who_what_and_facts():
    text = brief(spec(facts={"date of birth": "April 12, 1988"}))
    assert "Dana, calm." in text and "What you want: Book." in text and "- date of birth: April 12, 1988" in text


def test_expectations_do_not_make_it_another_call():
    assert seed_hash(spec()) == seed_hash(spec(name="Other", expect={"end_steps": [CONFIRM]}))
    assert seed_hash(spec()) != seed_hash(spec(goal="Cancel."))


def test_every_seeded_agent_has_callers_that_can_call(client):
    """Each caller expects a real end step, and every {{record.*}} can be filled in."""
    with session_scope() as s:
        for agent_id, n in ((CLINIC, 6), ("claim_status_caller", 3), ("appointment_reminder", 3)):
            rows = store.list_seeds(s, agent_id)
            assert len(rows) == n and {r.created_by for r in rows} == {"seed"}
            agent = AgentConfig.from_dict(store.config_at(s, agent_id, "draft"))
            ends = {x.id for x in agent.nodes if x.end}
            for row in rows:
                spec_ = seeds.spec_of(row)
                assert spec_.expect.end_steps[0] in ends
                record = get_record(spec_.record_id) if spec_.record_id else None
                filled = fill(spec_.model_dump(), record, row.id)
                assert "{{" not in str(filled)


def test_a_caller_knows_the_appointment_they_have(monkeypatch):
    """Asked "is that the one?", they said "I'm not sure" and were sent to the front desk."""
    james = spec(
        facts={"full name": "james okafor", "date of birth": "September 30, 1975"}, goal="Move my Wednesday visit."
    )
    known = with_appointment(james, TODAY).facts["upcoming appointment"]
    appt = next(a for a in new_dataset(TODAY)["appointments"] if a["patient_id"] == "pat-1002")
    assert spoken_time(appt["time"]) in known and "Dr. Michael Grant" in known and "names another day" in known
    assert "the only one" in known
    data = new_dataset(TODAY)
    monkeypatch.setattr(
        seeds.dataset, "new_dataset", lambda today=None: {**data, "appointments": [*data["appointments"], dict(appt)]}
    )
    assert "the next of 2" in with_appointment(james, TODAY).facts["upcoming appointment"]
    # So do the hundred patients of the call sets, whom the copilot meets in the calls.
    monkeypatch.undo()
    dolores = with_appointment(spec(facts={"full name": "Dolores Wojtas"}), TODAY)
    assert " at 9:30 AM with Dr. Michael Grant" in dolores.facts["upcoming appointment"]
    robert = with_appointment(spec(facts={"full name": "Robert Kim"}), TODAY)
    assert robert.facts["upcoming appointment"] == "Robert Kim has none."
    for unknown in (spec(facts={"full name": "Marcus Bell"}), spec(record_id="appointment-appt-5001")):
        assert with_appointment(unknown, TODAY) == unknown
    # It moves with the day, so it is no part of who the caller is.
    assert "upcoming appointment" not in james.facts


def test_values_and_forbidden_phrases_are_judged_with_the_record_of_that_day(client):
    claim = spec(
        record_id="claim-nf2026-118804",
        expect={"collected": {"paid_amount": "{{record.facts.paid_amount}}", "x": "*"}, "never_said": ["tax fraud"]},
    )
    config_ = AgentConfig.from_dict(client.get("/api/agents/claim_status_caller").json()["draft"]["config"])
    paid = str(get_record("claim-nf2026-118804")["facts"]["paid_amount"])
    said = [{"role": "agent", "text": "This is not tax fraud.", "seq": 1, "step": None}]
    done = {**call(end_step="wrap_up"), "collected": {"paid_amount": f"${paid}", "x": "y"}, "turns": [], "path": []}
    assert judge(claim, config_, [], done) == []
    bad = judge(claim, config_, [], {**done, "collected": {"x": ""}, "turns": said})
    assert len(bad) == 3 and any("tax fraud" in b for b in bad)


def test_a_duplicated_agent_gets_its_own_seeds(client):
    body = {"mode": "duplicate", "from_agent_id": CLINIC}
    copy = client.post("/api/agents", json=body).json()["agent"]["id"]
    mine, theirs = (client.get(f"/api/agents/{a}/seeds").json() for a in (copy, CLINIC))
    assert [x["name"] for x in mine] == [x["name"] for x in theirs] and len(mine) == 6
    assert not {x["id"] for x in mine} & {x["id"] for x in theirs}
    assert client.delete(f"/api/agents/{copy}").status_code == 204
    assert len(client.get(f"/api/agents/{CLINIC}/seeds").json()) == 6


# ---- calls on an unsaved agent -------------------------------------------------------------


async def test_a_seed_runs_on_a_config_that_is_no_version(client, config, fake_call):
    config.persona = "Something nobody saved."
    call_id = await run_seed(CLINIC, config, spec(), seed_id="sd_x", meta={"proposal_id": "p1"})
    with session_scope() as s:
        row = store.get_call(s, call_id)
        assert row.version_number is None and row.source == "simulated"
        assert row.meta["proposal_id"] == "p1" and row.meta["seed"] == "sd_x"
        assert store.call_config(s, row)["persona"] == "Something nobody saved."
        assert trace.load_trace(s, call_id)["outcome"] == "hung_up"
        assert store.latest_version(s, CLINIC).number == 1  # nothing was saved
        assert store.seed_runs(
            s, agent_id=CLINIC, config_hash=store.config_hash(config), seed_hash=seed_hash(spec())
        ) == [call_id]
        assert s.get(SeedRun, call_id).cost_usd is not None
    # Hidden from the Calls tab unless asked for.
    listed = [c["id"] for c in client.get(f"/api/agents/{CLINIC}/calls").json()]
    unsaved = [c["id"] for c in client.get(f"/api/agents/{CLINIC}/calls?unsaved=1").json()]
    assert call_id not in listed and call_id in unsaved
    assert client.delete(f"/api/agents/{CLINIC}").status_code == 204  # and it goes with its agent


async def test_never_more_than_six_at_once(client, config, fake_call, monkeypatch):
    now, most, real = 0, 0, seeds.run_call

    async def counting(*args):
        nonlocal now, most
        now += 1
        most = max(most, now)
        try:
            return await real(*args)
        finally:
            now -= 1

    monkeypatch.setattr(seeds, "run_call", counting)
    ids = await asyncio.gather(*(run_seed(CLINIC, config, spec()) for _ in range(9)))
    assert len(set(ids)) == 9 and most == seeds.MAX_PARALLEL


def test_an_unsaved_agent_with_errors_is_refused_and_leaves_nothing(client, config):
    config.nodes[0].edges[0].target = "nowhere"
    with pytest.raises(LaunchError) as e:
        prepare_call({"agent_id": CLINIC}, config=config)
    assert e.value.code == "invalid_agent"
    with session_scope() as s, pytest.raises(store.NotFound):
        store.get_snapshot(s, store.config_hash(config))


def test_the_hash_ignores_what_a_call_cannot_see(config):
    other = config.model_copy(deep=True)
    other.guidelines, other.nodes[0].meta = [], {"why": "x"}
    assert store.config_hash(other) == store.config_hash(config)
    other.nodes[0].edges[0].description = "Different."
    assert store.config_hash(other) != store.config_hash(config)


def test_costs():
    """The price list is a package's, so only how the numbers relate is checked."""

    def cost(model="gpt-6.1-terra", input_tokens=0, output_tokens=0, cached_tokens=0):
        return costs.cost_usd(
            model, input_tokens=input_tokens, output_tokens=output_tokens, cached_tokens=cached_tokens
        )

    assert cost() == 0
    assert 0 < cost(input_tokens=1000, cached_tokens=1000) < cost(input_tokens=1000) < cost(output_tokens=1000)
    assert cost("openai:gpt-6.1-terra", input_tokens=1000) == cost(input_tokens=1000)
    assert cost("no-such-model", input_tokens=1) is None
    assert costs.add(1.0, None) is None and costs.add(1.0, 0.5) == 1.5
