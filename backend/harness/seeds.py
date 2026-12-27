#
# Seeds: simulated callers that test a change (copilot/gate.py) or answer the copilot's "what would happen".
#
#   call_id = await run_seed("clinic_scheduler", config, seed)     # a caller agent plays it, turn by turn
#   judge(seed, config, rules, trace.load_trace(s, call_id))       # [] = passed, else why not, in words
#
# A seed says who is calling, what they want and what they know. It names no path through the graph,
# so it survives changes to it. A second LLM improvises the caller against whatever the agent says;
# code decides whether the call went well: how it ended, what changed in the records, and the
# agent's rules.
#
# At most MAX_PARALLEL run at once, over everything in this process that runs seeds.
#

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, Optional
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent_builder.rules import check_trace
from agent_builder.schema import AgentConfig, Rule
from app import costs, store
from app.db import session_scope
from app.settings import SEED_CALLER_MODEL, SEEDS_DIR
from mocks import dataset
from mocks.tools import SIDE_EFFECT_KINDS, norm_name

from .assertions import evaluate, plain_line
from .runner import RunOptions, run_call
from .scenarios import Expect, Scenario, fill

MAX_PARALLEL = 6

_slots: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()

EFFECT_WORDS = {"appointment_booked": "booked", "appointment_cancelled": "cancelled"}


class SeedExpect(BaseModel):
    # A misspelled check must be refused, never silently dropped (it would always pass).
    model_config = ConfigDict(extra="forbid")

    end_steps: list[str] = Field(default_factory=list, description="Ids of the end steps a good call ends in.")
    side_effects: dict[str, int] = Field(
        default_factory=dict, description="Exact counts: appointment_booked, appointment_cancelled."
    )
    collected: dict[str, str] = Field(
        default_factory=dict, description='Values the agent has to write down: {"reason": "cough"}, or "*" for any.'
    )
    never_said: list[str] = Field(default_factory=list, description="Phrases the agent must not say.")

    @field_validator("side_effects")
    @classmethod
    def _known(cls, value: dict[str, int]) -> dict[str, int]:
        for kind, count in value.items():
            if kind not in SIDE_EFFECT_KINDS or count < 0:
                raise ValueError(f"use a count of 0 or more for one of {', '.join(SIDE_EFFECT_KINDS)}")
        return value


class SeedSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="A few words, as a list shows it: 'Moves an appointment'.")
    caller: str = Field(min_length=1, description="Who is on the phone and how they talk.")
    goal: str = Field(min_length=1, description="What they want from this call, and anything they will do in it.")
    facts: dict[str, str] = Field(
        default_factory=dict,
        description="What they can answer when asked, such as full name and date of birth. Leave out the day of an "
        "appointment they have: it moves with today's date and is looked up when they call.",
    )
    record_id: Optional[str] = Field(default=None, description="Outgoing agents: the record the call is about.")
    max_turns: int = Field(default=14, ge=1, le=30)
    expect: SeedExpect = Field(default_factory=SeedExpect)


def spec_of(seed: Any) -> SeedSpec:
    """The spec of a stored row (app.models.Seed)."""
    return SeedSpec(**{k: getattr(seed, k) for k in store.SEED_FIELDS})


def load_file(agent_id: str) -> dict[str, SeedSpec]:
    """The seeds an agent starts with: harness/seeds/<agent_id>.json, {seed id: spec}."""
    path = SEEDS_DIR / f"{agent_id}.json"
    raw = json.loads(path.read_text()) if path.exists() else {}
    return {k: SeedSpec.model_validate(v) for k, v in raw.items()}


def brief(seed: SeedSpec) -> str:
    facts = "".join(f"\n- {k}: {v}" for k, v in seed.facts.items())
    return (
        f"You are {seed.caller}\n\nWhat you want: {seed.goal}\n\nWhat you know:{facts or ' nothing beyond that.'}\n\n"
        "Say dates and numbers the way people say them out loud. When what you wanted is settled and the other "
        "side says goodbye, hang up."
    )


def with_appointment(seed: SeedSpec, today: Optional[date] = None) -> SeedSpec:
    """The caller knows the appointment they have, as anybody who calls about one does. Otherwise they answer "I'm not
    sure" when the agent reads out the right one. The mock records move with today, so it is looked up for the call."""
    data = dataset.new_dataset(today)
    said = {norm_name(v) for k, v in seed.facts.items() if "name" in k.lower()}
    who = next((p for p in dataset.all_patients(data) if norm_name(p["full_name"]) in said), None)
    if who is None or seed.record_id is not None:
        return seed
    mine = [
        a
        for a in dataset.all_appointments(data)
        if a["patient_id"] == who["patient_id"] and a["status"] == "scheduled" and a["date"] >= data["today"]
    ]
    known = f"{who['full_name']} has none."
    if mine:
        a = min(mine, key=lambda x: (x["date"], x["time"]))
        day, doctor = dataset.spoken_date(date.fromisoformat(a["date"])), dataset.provider(data, a["provider_id"])
        only = "It is the only one. " if len(mine) == 1 else f"It is the next of {len(mine)}. "
        known = (
            f"{day} at {dataset.spoken_time(a['time'])} with {dataset.provider_label(doctor)}. {only}"
            "If anything above names another day, this is the one it means."
        )
    return seed.model_copy(update={"facts": {**seed.facts, "upcoming appointment": known}})


# Raise it when the way a caller is played changes: calls made the old way don't count for the new one.
CALLER_STYLE = 2


def seed_hash(seed: SeedSpec) -> str:
    """Seeds that make the same call. What is expected of it can change without running it again."""
    doc = seed.model_dump(exclude={"name", "expect"})
    key = json.dumps([doc, SEED_CALLER_MODEL, CALLER_STYLE], sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest()[:16]


async def run_seed(
    agent_id: str,
    config: AgentConfig,
    seed: SeedSpec,
    *,
    seed_id: str = "seed",
    purpose: str = "test",
    meta: Optional[dict] = None,
    on_start: Optional[Callable[[], None]] = None,
    on_call: Optional[Callable[[str], None]] = None,
) -> str:
    """One simulated call, stored like any other. Returns its call id. Raises LaunchError if the config can't run.
    `on_start` is called once it has its turn: at most MAX_PARALLEL run, the others wait. `on_call` gets the call's id
    as soon as it is stored, to follow it live."""
    loop = asyncio.get_running_loop()
    slots = _slots.setdefault(loop, asyncio.Semaphore(MAX_PARALLEL))
    scenario = Scenario(
        id=seed_id,
        agent=agent_id,
        brief=brief(with_appointment(seed)),
        record_id=seed.record_id,
        max_turns=seed.max_turns,
    )
    async with slots:
        if on_start:
            on_start()
        run = await run_call(
            scenario,
            RunOptions(
                config=config,
                caller_model=SEED_CALLER_MODEL,
                meta={"seed": seed_id, **(meta or {})},
                on_call_started=on_call,
            ),
        )
    cost = costs.add(costs.of_call(run.model, run.agent_usage), costs.of_call(run.caller_model, run.caller_usage))
    with session_scope() as s:
        store.add_seed_run(
            s,
            call_id=run.call_id,
            agent_id=agent_id,
            config_hash=store.config_hash(config),
            seed_hash=seed_hash(seed),
            cost_usd=cost,
            seed_id=seed_id,
            purpose=purpose,
        )
    return run.call_id


def judge(seed: SeedSpec, config: AgentConfig, rules: list[Rule], call: dict) -> list[str]:
    """Why a call (app.trace.load_trace) was not a good one, in words. Empty when it passed.

    `config` is the agent it ran on; `rules` may come from a later draft."""
    failed = []
    if call["outcome"] == "error":
        failed.append(f"the call broke: {'; '.join(call['errors']) or 'no reason recorded'}")
    if seed.expect.end_steps:
        expected = [n for n in config.nodes if n.id in seed.expect.end_steps]
        good = {n.name for n in expected}
        # A step that was the end when the caller was written, and now asks "anything else?", was still reached.
        went_on = {n.name for n in expected if not n.end} & set(call["path"])
        ended = call["outcome"] == "completed" and call["end_step"] in good
        if not ended and not (went_on and call["outcome"] in ("completed", "hung_up")):
            failed.append(f"{_ending(call)}, expected to end in {' or '.join(sorted(good)) or 'a step that is gone'}")
    elif call["outcome"] == "max_turns":
        failed.append(_ending(call))
    counts = Counter(e.get("kind") for e in call["side_effects"])
    two = _has_two(seed.expect.side_effects, counts)
    if two:
        failed.append("the old appointment is still there, so the caller now has two")
    for kind, expected in seed.expect.side_effects.items():
        count = counts[kind]
        if count != expected and not (two and kind == "appointment_cancelled"):
            failed.append(f"{count} appointments were {EFFECT_WORDS[kind]}, expected {expected}")
    failed += _said_and_collected(seed, call)
    ended = {"outcome": call["outcome"], "end_step": call["end_step"]}
    for rule in rules:
        found = check_trace(rule, call["events"], config, ended)
        if found.status == "violated":
            failed.append(f"broke the rule '{rule.text}'")
    return failed


def _has_two(expected: dict[str, int], counts: Counter) -> bool:
    """Whether this was meant to be a move, and only the new appointment was made."""
    booked, cancelled = "appointment_booked", "appointment_cancelled"
    move = expected.get(booked, 0) > 0 and expected.get(cancelled, 0) > 0
    return move and counts[booked] >= expected[booked] and not counts[cancelled]


def _said_and_collected(seed: SeedSpec, call: dict) -> list[str]:
    """The scenario checks (harness/assertions.py) for values and forbidden phrases. {{record.*}} is filled in as it
    was on the day of the call."""
    if not (seed.expect.collected or seed.expect.never_said):
        return []
    spec = {"fields": seed.expect.collected, "agent_must_not_say": seed.expect.never_said}
    at = next((e["at"] for e in call["events"] if e.get("at")), None)
    day = datetime.fromisoformat(at).date() if at else None
    record = dataset.get_record(seed.record_id, day) if seed.record_id else None
    found = evaluate(Expect.model_validate(fill(spec, record, "seed")), call)
    return [plain_line(r) for r in found if not r.passed and r.name.startswith(("field:", "agent_must_not_say:"))]


def _ending(call: dict) -> str:
    where = call["end_step"] or "the start"
    return {
        "completed": f"ended in {where}",
        "hung_up": f"the caller hung up in {where}",
        "max_turns": f"was still going in {where} when it ran out of turns",
    }.get(call["outcome"], f"stopped in {where}")
