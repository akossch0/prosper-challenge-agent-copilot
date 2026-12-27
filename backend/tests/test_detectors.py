"""Which stored calls broke a guideline, and what becomes of a finding, on the tests' own calls."""

import time

import pytest
from fastapi.testclient import TestClient

from agent_builder.schema import AgentConfig
from app import store
from app.db import session_scope, utcnow
from app.models import Call, Event
from app.server import create_app
from copilot import chats, context, findings, numbers, proposals, stream
from copilot.broken import Broken
from copilot.runtime import Ended, Usage
from tests.helpers import fake_seed_calls, import_calls
from tests.test_proposals import MOVE_FIX, MOVE_RULE

CLINIC = "clinic_scheduler"


@pytest.fixture
def full(tmp_db, monkeypatch):
    """The API with the tests' stored calls."""
    monkeypatch.delenv("DEV", raising=False)
    monkeypatch.setattr(stream, "_channels", {})
    monkeypatch.setattr(chats, "_live", {})
    with TestClient(create_app()) as c:
        assert import_calls(monkeypatch) == 79
        yield c


def detect(client, agent=CLINIC) -> list[dict]:
    return client.post(f"/api/agents/{agent}/findings/run").json()["findings"]


def numbers_of(finding) -> list[str]:
    return [c["call_id"][-3:] for c in finding["calls"]]


# ---- the check over the calls -------------------------------------------------------------------------


def test_a_finding_says_what_went_wrong_and_counts_every_ending(full):
    booked = next(f for f in detect(full) if f["rule_id"] == "rule_booked")
    assert booked["title"] == "slot_selected before an appointment was booked" and booked["count"] == 3
    assert booked["guideline"] == "Only tell a caller an appointment is booked once it is."
    assert booked["check"] == "The appointment is booked before the agent moves on to confirming it."
    assert booked["guideline_id"] == "gl_booked" and numbers_of(booked) == ["036", "038", "051"]
    with session_scope() as s:  # once there is a check for moves, all six count, however they ended
        draft = store.config_at(s, CLINIC, "draft")
        next(g for g in draft["guidelines"] if g["id"] == "gl_move")["checks"] = [MOVE_RULE]
        store.save_draft(s, CLINIC, draft)
    moved = next(f for f in detect(full) if f["rule_id"] == "rule_move")
    assert numbers_of(moved) == ["018", "099", "126", "138", "156", "177"] and moved["of"] == 22


def test_the_page(full):
    empty = full.get(f"/api/agents/{CLINIC}/findings").json()
    assert empty["last_run"] is None and empty["findings"] == []
    first = detect(full)
    counts = [f["count"] for f in first]
    assert len(first) > 1 and counts == sorted(counts, reverse=True)
    assert {f["group"] for f in first} == {"suggested"} and "severity" not in first[0]
    assert {f["id"] for f in detect(full)} == {f["id"] for f in first}  # again changes nothing
    assert detect(full, "claim_status_caller") == []  # no calls


def test_one_thing_on_two_versions_is_one_finding():
    def found(calls, of):
        return Broken(
            rule_id="r", title="T", detail=f"{len(calls)} of {of} calls.", calls=calls, of=of, step_ids=[str(of)]
        )

    both = findings._together({3: found([("c", 1)], 60), 1: found([("a", 1), ("b", 2)], 100)})
    assert (both.calls, both.of, both.step_ids) == ([("c", 1), ("a", 1), ("b", 2)], 160, ["60"])
    assert both.detail == "Version 3: 1 of 60 calls. Version 1: 2 of 100 calls."
    one = findings._together({3: found([("c", 1)], 60)})
    assert one.detail == "Version 3: 1 of 60 calls."  # one alone says which, too


def copies(source: str, version: int, n: int) -> None:
    """Production calls on `version` that went like a stored one."""
    with session_scope() as s:
        call, events = s.get(Call, source), store.call_events(s, source)
        same = call.model_dump(exclude={"id", "version_number", "source"})
        for i in range(n):
            copy = f"v{version}-{source[-3:]}-{i}"
            s.add(Call(**same, id=copy, version_number=version, source="mock_production"))
            s.flush()
            for e in events:
                s.add(Event(call_id=copy, seq=e.seq, type=e.type, step=e.step, data=e.data, at=e.at))


def next_version(persona: str) -> None:
    with session_scope() as s:
        store.save_draft(s, CLINIC, {**store.config_at(s, CLINIC, "draft"), "persona": persona})
        store.create_version(s, CLINIC)


def test_the_current_versions_findings_come_first_and_the_copilot_is_told_which_they_are(full):
    """Double bookings on version 1, and fewer calls with another problem on version 2, the draft's."""
    with session_scope() as s:
        draft = store.config_at(s, CLINIC, "draft")
        next(g for g in draft["guidelines"] if g["id"] == "gl_move")["checks"] = [MOVE_RULE]
        store.save_draft(s, CLINIC, draft)
        store.get_version(s, CLINIC, 1).config = store.canonical(draft)  # version 1 has the check, too
        for call_id in ("clinic_scheduler-036", "clinic_scheduler-038", "clinic_scheduler-051"):
            s.get(Call, call_id).source = "simulated"  # so version 1 has only the double bookings
    next_version("Be brief.")
    copies("clinic_scheduler-036", 2, 2)

    def broken():
        rows = detect(full)
        return {f["rule_id"]: f for f in rows}, [f["rule_id"] for f in rows]

    by, order = broken()
    now, old = by["rule_booked"], by["rule_move"]
    assert now["count"] == 2 < old["count"] == 6
    assert order.index("rule_booked") < order.index("rule_move") and order[0] == "rule_booked"
    assert now["detail"].startswith("Version 2: 2 of ") and old["detail"].startswith("Version 1: 6 of ")
    assert "Version 1" not in now["detail"] and "Version 2" not in old["detail"] and ".'" not in now["detail"]

    def told(f):
        with session_scope() as s:
            return findings.in_words(s, findings.get(s, f["id"]))

    assert "Its calls ran on version 2. The draft is based on version 2.\n" in told(now)
    assert "Its calls ran on version 1. The draft is based on version 2: these calls are older.\n" in told(old)
    with session_scope() as s:
        listed = context.instructions(s, CLINIC)
    assert "The draft is based on version 2." in listed
    assert f"[{now['id']}] {now['title']}: 2 of {now['of']} calls on version 2\n" in listed
    assert "calls on version 1, older than the draft's" in listed

    full.post(f"/api/agents/{CLINIC}/versions/1/restore")  # back to version 1: now that one is the draft's
    with session_scope() as s:
        assert store.current_version(s, CLINIC) == 1
        store.save_draft(s, CLINIC, {**store.config_at(s, CLINIC, "draft"), "persona": "One word more."})
        assert store.current_version(s, CLINIC) == 1  # and it stays that, however much is edited
    assert broken()[1] == order  # the page goes by the newest version with calls, the copilot by the draft's
    with session_scope() as s:
        first = [f.rule_id for f in findings.list_for(s, CLINIC)]
    assert first.index("rule_move") < first.index("rule_booked") and "these calls are not from it" in told(now)
    with session_scope() as s:
        store.save_draft(s, CLINIC, store.config_at(s, CLINIC, 2))
    next_version("Be very brief.")
    assert "The draft is based on version 4: these calls are older. There are no stored calls on version 4" in told(now)


def test_the_background_numbers(full):
    with session_scope() as s:
        cases = findings.cases_of(s, CLINIC)[1]
        config = AgentConfig.from_dict(store.get_version(s, CLINIC, 1).config)
    text = numbers.in_words(cases, config)
    assert text.startswith("79 stored calls. These are counts, not problems.") and "clinic_scheduler-0" in text
    one = numbers.in_words(cases, config, "pick_slot")
    assert "hung up here: clinic_scheduler-018" in one and "verify_identity" not in one


# ---- the life of a finding -----------------------------------------------------------------


class Proposes:
    """A copilot that proposes the known fix at once."""

    async def run(self, turn):
        self.turn = turn
        with session_scope() as s:
            chat_id = chats.list_for(s, CLINIC)[0]["id"]
            row = proposals.create(s, CLINIC, kind="graph", ops=MOVE_FIX, title="Fix", chat_id=chat_id)
            self.pid = proposals.finish(s, row.id).id
        yield Ended("done", [], Usage())


# Confirmed without booking. A moved appointment, booked before it was confirmed, on the way the fix changes. A plain
# booking: the check applies, but it never gets to what the fix changed.
BROKEN, KEPT, AROUND = "clinic_scheduler-036", "clinic_scheduler-099", "clinic_scheduler-001"


def new_calls(
    n: int,
    *,
    broken: int = 0,
    version: int = 2,
    source_: str = "mock_production",
    name: str = "new",
    like: str | None = KEPT,
) -> None:
    """Calls that came in, on version 2 unless said, some of them doing it again and the rest like another call."""
    with session_scope() as s:
        store.create_version(s, CLINIC)
        for i in range(n):
            source = s.get(Call, BROKEN if i < broken else like) if i < broken or like else None
            call = Call(
                id=f"{name}-{i}",
                agent_id=CLINIC,
                version_number=version,
                source=source_,
                outcome="completed",
                end_step=source.end_step if source else "transfer",
                started_at=utcnow(),
            )
            s.add(call)
            s.flush()
            for e in store.call_events(s, source.id) if source else []:
                s.add(Event(call_id=call.id, seq=e.seq, type=e.type, step=e.step, data=e.data, at=e.at))


@pytest.mark.parametrize("again", [False, True])
def test_from_suggested_to_watching_to_resolved_or_back(full, monkeypatch, again):
    fake_seed_calls(monkeypatch, CLINIC)
    copilot = Proposes()
    monkeypatch.setattr(chats, "_runtime", copilot)
    f = next(x for x in detect(full) if x["rule_id"] == "rule_booked")

    r = full.post(f"/api/findings/{f['id']}/investigate")
    assert r.status_code == 202 and r.json()["chat"]["title"] == f["title"]
    for _ in range(300):
        time.sleep(0.01)
        if not chats._live and hasattr(copilot, "pid"):
            break
    assert "Load `fix-from-calls`" in copilot.turn.context and "clinic_scheduler-036 (line" in copilot.turn.context

    def now():
        page = full.get(f"/api/agents/{CLINIC}/findings").json()
        return next(x for x in page["findings"] if x["id"] == f["id"])

    assert now()["group"] == "ready_to_review" and now()["proposal_id"] == copilot.pid
    r = full.post(f"/api/proposals/{copilot.pid}/apply", json={"accept": ["calls_not_run"]})
    assert r.json()["proposal"]["record"]["finding_id"] == f["id"]
    assert (now()["group"], now()["since_fix"]) == ("watching", {"calls": 0, "again": 0})
    heard = [e["finding"]["group"] for e in stream._channels[CLINIC].recent if e["type"] == "finding.updated"]
    assert heard[-1] == "watching" and "ready_to_review" in heard

    # The old calls are still there. Only new ones, on a version that has the fix, say anything about it.
    new_calls(findings.ENOUGH_NEW_CALLS, broken=1, version=1, name="old-version")
    new_calls(findings.ENOUGH_NEW_CALLS, version=2, source_="simulated", name="simulated")
    detect(full)
    assert (now()["group"], now()["since_fix"]) == ("watching", {"calls": 0, "again": 0})
    # Nor do calls the check doesn't apply to, or that never came to a step the fix changed.
    new_calls(findings.ENOUGH_NEW_CALLS + 5, name="elsewhere", like=None)
    new_calls(findings.ENOUGH_NEW_CALLS + 5, name="around", like=AROUND)
    detect(full)
    assert (now()["group"], now()["since_fix"]) == ("watching", {"calls": 0, "again": 0})
    new_calls(findings.ENOUGH_NEW_CALLS - 1, name="nearly")
    detect(full)
    assert (now()["group"], now()["since_fix"]) == ("watching", {"calls": findings.ENOUGH_NEW_CALLS - 1, "again": 0})
    new_calls(1, broken=int(again))
    detect(full)
    if again:
        assert now()["group"] == "suggested"
        assert now()["came_back"] is True and now()["since_fix"]["again"] == 1
    else:
        assert now()["group"] == "resolved"


def test_a_person_can_dismiss_and_reopen(full):
    f = detect(full)[0]
    url = f"/api/findings/{f['id']}"

    def group():
        return next(x["group"] for x in detect(full) if x["id"] == f["id"])

    assert full.patch(url, json={"status": "dismissed"}).json()["group"] == "dismissed"
    assert group() == "dismissed"  # and it stays that way
    assert full.patch(url, json={"status": "open"}).json()["group"] == "suggested"
    assert full.patch(url, json={"status": "nope"}).status_code == 422
    assert full.patch("/api/findings/nope", json={"status": "open"}).status_code == 404
