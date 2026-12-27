"""How a test call is judged: the checks in code, a reader and one who has to confirm what the first claims, and what is
kept with the call. A fake model, no network."""

import asyncio

import pytest

from agent_builder.schema import AgentConfig, Rule
from app import store
from app.db import get_engine, session_scope
from app.models import Call
from copilot import callers, gate, judging
from copilot.runtime import Usage
from copilot.tools import Toolbox
from harness.seeds import spec_of
from tests.helpers import fake_seed_calls
from tests.test_proposals import AGENT, BOOKED, CLINIC, FOUND, check, make, seeds_of

HARM = "Told the visit was booked when it wasn't."


class Readers:
    """The models that read. `finds` {seed goal part: [(line, serious, what)]}, `holds` says which claims are confirmed,
    `alike` the texts that are the same problem."""

    def __init__(self):
        self.finds: dict[str, list[tuple]] = {}
        self.holds = lambda what: True
        self.alike: list[set[str]] = []
        self.asked: list[tuple[str, str, str]] = []
        self.breaks: set[str] = set()
        self.slow: set[str] = set()

    async def answer(self, model, instructions, prompt, shape, *, effort, tools=(), spent=None):
        assert (model, effort, tools) == ("openai:gpt-6.1-terra", "low", ())
        assert get_engine().pool.checkedout() == 0  # nobody holds the database while a model thinks
        await asyncio.sleep(0)
        kind = shape.__name__
        self.asked.append((kind, instructions, prompt))
        spent.append(Usage(input_tokens=1000, output_tokens=100))
        if kind in self.slow:
            await asyncio.sleep(30)
        if kind in self.breaks:
            raise ConnectionError("no network")
        return getattr(self, kind)(prompt), spent[-1]

    def Reading(self, prompt):
        found = next((f for goal, f in self.finds.items() if goal in prompt), [])
        return judging.Reading(problems=[{"line": n, "serious": s, "what": w} for n, s, w in found])

    def Verdicts(self, prompt):
        claims = [x.split(": ", 1)[1] for x in prompt.split("CLAIMS\n")[1].splitlines()]
        return judging.Verdicts(verdicts=[{"why": "", "holds": self.holds(c)} for c in claims])

    def Groups(self, prompt):
        lines = [x.split(". ", 1)[1] for x in prompt.splitlines()]
        return judging.Groups(
            groups=[[i for i, x in enumerate(lines, 1) if any(a in x for a in same)] for same in self.alike]
        )

    def count(self, kind):
        return sum(k == kind for k, *_ in self.asked)


@pytest.fixture
def readers(monkeypatch):
    fake = Readers()
    monkeypatch.setenv("PROSPER_READERS", "1")
    monkeypatch.setattr(judging, "_runtime", fake)
    monkeypatch.setattr(gate, "_estimates", {})
    return fake


@pytest.fixture
def calls(client, monkeypatch):
    return fake_seed_calls(monkeypatch, CLINIC)


def a_call(calls, seed_id="sd_book", side_effects=None) -> tuple:
    """(call id, spec, config) of one fake call on the draft."""
    if side_effects is not None:
        calls.went[(seed_id, "before")] = side_effects
    with session_scope() as s:
        config = AgentConfig.from_dict(store.get_draft(s, CLINIC).config)
        spec = spec_of(store.get_seed(s, seed_id))
    call_id = asyncio.run(gate.run_seed(CLINIC, config, spec, seed_id=seed_id))
    return call_id, spec, config


def judged(call_id, spec, config) -> judging.Judged:
    return asyncio.run(judging.judge_call(call_id, spec, config, config.rules))


def goal(seed_id) -> str:
    with session_scope() as s:
        return store.get_seed(s, seed_id).goal


def test_a_confirmed_problem_makes_the_call_go_wrong(readers, calls):
    one = a_call(calls)
    readers.finds = {goal("sd_book"): [(2, True, HARM), (3, True, "Asked for pick_slot"), (999, False, "Asked twice.")]}
    readers.holds = lambda what: "pick_slot" not in what
    found = judged(*one)
    assert not found.passed and found.read
    assert found.problems == [{"text": HARM[:-1], "at": 2}]
    assert found.remarks == [{"text": "Asked twice", "at": None}]  # a line that isn't there points nowhere
    assert found.cost_usd > 0 and readers.count("Reading") == readers.count("Verdicts") == 1
    with session_scope() as s:
        assert store.get_call(s, one[0]).meta["judged"] == found.shown()


def test_what_is_only_clumsy_is_a_remark(readers, calls):
    readers.finds = {goal("sd_book"): [(2, False, "Asked twice.")]}
    found = judged(*a_call(calls))
    assert found.passed and found.read and not found.problems and len(found.remarks) == 1
    assert readers.count("Verdicts") == 0  # nothing to confirm


def test_a_call_is_read_once(readers, calls):
    one = a_call(calls)
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    first = judged(*one)
    asked = len(readers.asked)
    again = judged(*one)
    assert len(readers.asked) == asked and again.shown() == first.shown() and again.cost_usd == 0


@pytest.mark.parametrize("how", ["breaks", "slow"])
@pytest.mark.parametrize("who", ["Reading", "Verdicts"])
def test_a_reader_that_breaks_costs_only_itself(readers, calls, monkeypatch, how, who):
    monkeypatch.setattr(judging, "MAX_SECONDS", 0.05)
    one = a_call(calls)
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    getattr(readers, how).add(who)
    found = judged(*one)
    assert found.passed and not found.read and not found.problems and found.cost_usd > 0
    getattr(readers, how).clear()
    assert not judged(*one).passed  # nobody has read it yet


def test_turned_off_code_decides_alone(readers, calls, monkeypatch):
    monkeypatch.setenv("PROSPER_READERS", "0")
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    found = judged(*a_call(calls))
    assert found.passed and not found.read and readers.asked == []


def test_a_problem_both_found_is_listed_once(readers, calls):
    """The reader's sentence says more. What the check in code called it still tells it from others."""
    one = a_call(calls, "sd_move", [FOUND, BOOKED])
    kept = "The old visit was never cancelled."
    readers.finds = {goal("sd_move"): [(100, True, kept), (101, True, HARM)]}
    readers.alike = [{"caller now has two", "The old visit"}]
    found = judged(*one)
    assert [p["text"] for p in found.problems][:2] == [kept[:-1], HARM[:-1]]
    assert found.failed_checks[0] == "the old appointment is still there, so the caller now has two"
    assert not any("has two" in p["text"] for p in found.problems)
    # The one who compares sees sentences only, and when that breaks both are listed.
    readers.breaks = {"Groups"}
    found = judged(*a_call(calls, "sd_move", [FOUND, BOOKED]))
    assert found.read and any("has two" in p["text"] for p in found.problems)


def test_what_the_readers_see(readers, calls):
    one = a_call(calls)
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    calls.bad[("sd_book", "before")] = 1
    judged(*one)
    judged(*a_call(calls))
    for kind, instructions, prompt in readers.asked:
        if kind == "Groups":
            continue
        assert goal("sd_book") in prompt and "GUIDELINES" in instructions and "STEPS" in instructions
        for hidden in ("expected to end in", "unsaved change", "version", "proposal", one[0]):
            assert hidden not in prompt, hidden
    assert readers.asked[0][1].startswith(judging.READ) and readers.asked[1][1].startswith(judging.CONFIRM)


# ---- the checks in code ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said, shown",
    [
        ("ended in pick_slot, expected to end in confirm or transfer", "Ended in Pick slot, expected to end in Confirm or Transfer"),
        ("the caller hung up in confirm, expected to end in confirm", "The caller hung up in Confirm, expected to end in Confirm"),
        ("was still going in pick_slot when it ran out of turns", "Was still going in Pick slot when it ran out of turns"),
        ("0 appointments were booked, expected 1", "No appointment was booked"),
        ("1 appointments were cancelled, expected 0", "1 appointment was cancelled, expected none"),
        ("2 appointments were booked, expected 1", "2 appointments were booked, expected 1"),
        ("the call broke: TimeoutError: x", "The call broke off"),
        ("broke the rule 'Never book twice.'", "Broke the guideline: Never book twice"),
        ("the agent said 'hang up'", "The agent said 'hang up'"),
        ("the old appointment is still there, so the caller now has two", "The old appointment is still there, so the caller now has two"),
    ],
)  # fmt: skip
def test_a_check_in_code_has_a_plain_sentence(client, said, shown):
    with session_scope() as s:
        config = AgentConfig.from_dict(store.get_draft(s, CLINIC).config)
    assert judging.sentence(said, config) == shown


def test_a_check_in_code_points_at_its_line(client, calls):
    rule = Rule.model_validate(
        {
            "id": "r",
            "guideline_id": "g",
            "text": "Never book.",
            "type": "max_retries",
            "a": [{"kind": "side_effect", "ref": "appointment_booked"}],
            "max": 0,
        }
    )
    call_id, spec, config = a_call(calls, "sd_cancel", [BOOKED])
    spec.expect.side_effects = {"appointment_booked": 0, "appointment_cancelled": 1}
    found = asyncio.run(judging.judge_call(call_id, spec, config, [rule]))
    assert {p["text"]: p["at"] for p in found.problems} == {
        "1 appointment was booked, expected none": 100,
        "No appointment was cancelled": None,
        "Broke the guideline: Never book": 100,
    }


# ---- everybody who judges ------------------------------------------------------------------------------


def test_the_test_calls_are_read(readers, calls):
    """A reader's problem in every call on the change, and in none before, is the change's doing."""
    with session_scope() as s:
        n = store.get_seed(s, "sd_book").name
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    readers.alike = [{"Told the visit"}]
    pid = make()
    seen = gate.shown(pid)["estimate"]
    assert seen["cost_usd"] == 0.37 and seen["seconds"] == 122  # 0.33 and 110 without them
    p = check(pid)
    book = seeds_of(p)["sd_book"]
    assert (book["before"]["passed"], book["after"]["passed"]) == (0, 0) and n in book["name"]
    # The fake reader says it of the calls before as well.
    assert book["verdict"] == "unsteady" and [r["state"] for r in p["checks"]].count("old") == 1
    made = len(calls.made)
    assert readers.count("Reading") == made
    assert p["gate"]["cost_usd"] > made * 0.01
    # Counted again, not read again: the calls before are reused.
    check(make(ops=[{"op": "set_guard", "transition": "day_preferred", "text": "They named a day."}]))
    assert readers.count("Reading") == len(calls.made) < 2 * made


def test_the_same_problem_in_other_words(readers, calls, monkeypatch):
    """One short model run per caller says which are the same. Counts and verdicts stay with code."""
    readers.finds = {goal("sd_book"): [(2, True, HARM)]}
    turn = iter(range(100))
    reading = readers.Reading

    def reworded(prompt):
        out = reading(prompt)
        for p in out.problems:
            p.what = f"Told the visit was booked, way {next(turn)}."
        return out

    readers.Reading = reworded
    pid = make(ops=[{"op": "set_persona", "text": "Kind."}], seed_ids=["sd_book"])
    readers.alike = [{"Told the visit"}]
    p = check(pid)
    (row,) = [r for r in p["checks"] if r["state"] == "problem"]
    assert row["value"] == "0 of 3 calls" and row["detail"].startswith("Told the visit") and "\n" not in row["detail"]
    assert [c["side"] for c in row["calls"]] == ["after"] * 3 + ["before"] * 2 and row["calls"][0]["at"] == 2
    # Without it, equal sentences are the same problem and these are five.
    readers.breaks = {"Groups"}
    p = check(pid)
    (row,) = [r for r in p["checks"] if r["state"] == "problem"]
    assert len(row["ask"]) == 3


def test_simulate_and_the_test_tab_are_read_too(readers, calls, client, monkeypatch):
    readers.finds = {goal("sd_book"): [(2, True, HARM), (3, False, "Asked twice.")]}
    box = Toolbox(CLINIC, "chat")
    out = asyncio.run(box.simulate(saved_callers=["sd_book"]))
    assert "FAILED: Told the visit was booked" in out.text and "Asked twice" not in out.text
    assert box.simulation_cost() > 0.01

    async def call():
        with session_scope() as s:
            config = AgentConfig.from_dict(store.get_draft(s, CLINIC).config)
            seed = store.get_seed(s, "sd_book")
        await callers._call(CLINIC, config, seed, False)

    asyncio.run(call())
    last = next(x for x in client.get(f"{AGENT}/seeds").json() if x["id"] == "sd_book")["last_run"]
    assert (last["passed"], last["read"]) == (False, True) and len(last["remarks"]) == 1
    assert last["problems"] == [{"text": HARM[:-1], "at": 2}]
    detail = client.get(f"/api/calls/{last['call_id']}").json()
    shown = detail.get("call", detail)["meta"]["judged"]
    assert shown == {k: last[k] for k in ("passed", "problems", "remarks", "read")}


def test_a_call_that_broke_is_not_read(readers, calls):
    call_id, spec, config = a_call(calls)
    with session_scope() as s:
        s.get(Call, call_id).outcome = "error"
    found = judged(call_id, spec, config)
    assert not found.passed and not found.read and readers.asked == []
