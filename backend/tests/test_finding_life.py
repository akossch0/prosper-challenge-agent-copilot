"""Where a finding stands: worked out from facts, with a person's word on top."""

import copy
import json

import pytest

from agent_builder.rules import when_broken
from agent_builder.schema import AgentConfig, Atom, Rule
from app import store
from app.db import session_scope, utcnow
from app.models import Call, Finding, FindingState, Proposal
from copilot import chats, findings, proposals, stream
from tests.test_detectors import BROKEN, CLINIC, KEPT, detect, full, new_calls  # noqa: F401
from tests.test_proposals import MOVE_FIX, MOVE_RULE

pytestmark = pytest.mark.usefixtures("full")


@pytest.fixture
def finding(full):  # noqa: F811
    return Life(full)


class Life:
    """The finding about bookings, and what happens to it."""

    def __init__(self, client):
        self.client = client
        self.id = next(f["id"] for f in detect(client) if f["rule_id"] == "rule_booked")

    def now(self) -> dict:
        page = self.client.get(f"/api/agents/{CLINIC}/findings").json()
        return next(f for f in page["findings"] if f["id"] == self.id)

    @property
    def group(self) -> str:
        return self.now()["group"]

    def card_agrees(self) -> bool:
        """The change's card says the same as the finding, about whether the fix is in the draft."""
        fix = self.now()["fix"]
        return self.client.get(f"/api/proposals/{fix['id']}").json()["in_draft"] is fix["in_draft"]

    def look(self) -> dict:
        detect(self.client)
        return self.now()

    def say(self, status: str) -> str:
        return self.client.patch(f"/api/findings/{self.id}", json={"status": status}).json()["group"]

    def propose(self) -> str:
        with session_scope() as s:
            chat = s.get(Finding, self.id).chat_id
        chat = chat or chats.create(CLINIC, title="Bookings")["id"]
        with session_scope() as s:
            findings.investigated_in(s, self.id, chat)
            row = proposals.create(s, CLINIC, kind="graph", ops=MOVE_FIX, title="Fix", chat_id=chat)
            return proposals.finish(s, row.id).id

    def fix(self) -> None:
        self.before = self.draft()
        pid = self.propose()
        r = self.client.post(f"/api/proposals/{pid}/apply", json={"accept": ["calls_not_run"]})
        assert r.status_code == 200, r.text
        self.after = self.draft()

    def draft(self) -> dict:
        return self.client.get(f"/api/agents/{CLINIC}").json()["draft"]["config"]

    def put(self, config: dict) -> None:
        """What undo and redo do."""
        assert self.client.put(f"/api/agents/{CLINIC}/draft", json={"config": config}).status_code == 200

    def save(self) -> int:
        with session_scope() as s:
            return store.create_version(s, CLINIC)[0].number


def test_done_by_hand_comes_back_with_a_new_call_only(finding):
    assert finding.say("resolved") == "resolved" and finding.now()["closed_by"] == "person"
    assert finding.look()["group"] == "resolved"  # the old calls don't count
    new_calls(3, version=1, name="good")
    assert finding.look()["group"] == "resolved"
    new_calls(5, broken=5, version=1, name="again")
    back = finding.look()
    assert (back["group"], back["came_back"], back["closed_by"]) == ("suggested", True, None)
    page = finding.client.get(f"/api/agents/{CLINIC}/findings").json()
    assert page["findings"][0]["id"] == finding.id  # what came back is first
    assert finding.say("resolved") == "resolved" and not finding.now()["came_back"]
    assert finding.look()["group"] == "resolved"  # those five have been seen now


def test_calls_dated_ahead_of_the_clock_dont_bring_it_back(finding):
    """The demo's calls run to December 28. Marked done before that, they are still old calls."""
    with session_scope() as s:
        for call_id in ("clinic_scheduler-036", "clinic_scheduler-038", "clinic_scheduler-051"):
            s.get(Call, call_id).started_at = utcnow().replace(year=2099)
    finding.say("resolved")
    assert finding.look()["group"] == "resolved"


def test_marked_done_before_the_time_was_kept(finding):
    with session_scope() as s:
        s.get(Finding, finding.id).status = "resolved"
        s.delete(s.get(FindingState, finding.id))
    assert finding.look()["group"] == "resolved"
    new_calls(1, broken=1, version=1)
    assert finding.look()["came_back"] is True


def test_resolved_by_itself_comes_back(finding):
    finding.fix()
    assert finding.save() == 2
    new_calls(findings.ENOUGH_NEW_CALLS, name="good")
    good = finding.look()
    assert (good["group"], good["closed_by"]) == ("resolved", "calls")
    new_calls(5, broken=5, version=1, name="without-the-fix")
    assert finding.look()["group"] == "resolved"  # that version never had the fix
    new_calls(1, broken=1, name="again")
    back = finding.look()
    assert (back["group"], back["came_back"], back["since_fix"]["again"]) == ("suggested", True, 1)


def test_put_back_goes_to_where_the_facts_put_it(finding):
    finding.fix()
    assert finding.group == "watching"
    for word in ("dismissed", "resolved"):
        assert finding.say(word) == word
        assert finding.say("open") == "watching"
    finding.put(finding.before)
    finding.say("dismissed")
    finding.propose()
    assert finding.group == "dismissed" and finding.say("open") == "ready_to_review"


@pytest.mark.parametrize("word", ["dismissed", "resolved"])
def test_applying_a_fix_starts_watching_whatever_was_said(finding, word):
    finding.say(word)
    finding.fix()
    assert finding.group == "watching"
    finding.put(finding.before)
    assert finding.group == "suggested"


def test_the_fix_taken_out_and_put_back(finding):
    def heard() -> list[str]:
        events = stream._channels[CLINIC].recent
        return [e["finding"]["group"] for e in events if e["type"] == "finding.updated"]

    finding.fix()
    finding.put(finding.before)
    gone = finding.now()
    assert gone["group"] == "suggested" and not gone["came_back"] and gone["fix"]["in_draft"] is False
    assert heard()[-1] == "suggested"
    waiting = finding.propose()
    assert finding.group == "ready_to_review" and finding.now()["proposal_id"] == waiting
    finding.client.post(f"/api/proposals/{waiting}/discard")
    finding.put(finding.after)
    assert finding.group == "watching" and heard()[-1] == "watching"


def test_an_edit_on_top_of_the_fix_doesnt_take_it_out(finding):
    finding.fix()
    finding.put({**finding.draft(), "persona": "Be brief."})
    assert finding.group == "watching"


def reworded(config: dict) -> dict:
    out = copy.deepcopy(config)
    for step in out["nodes"]:
        for m in step["task_messages"]:
            m["content"] += " Be kind."
        for t in step["edges"]:
            t["description"] += " Be sure."
    return out


def with_edge(config: dict, function: str, **fields) -> dict:
    out = copy.deepcopy(config)
    next(t for n in out["nodes"] for t in n["edges"] if t["function"] == function).update(fields)
    return out


def test_wording_leaves_a_fix_in_and_a_step_of_its_route_put_back_takes_it_out(finding):
    finding.fix()
    fixed = finding.after
    old = next(t for n in finding.before["nodes"] for t in n["edges"] if t["function"] == "appointment_found")
    finding.put(reworded(fixed))
    assert finding.group == "watching" and finding.card_agrees()
    finding.put(with_edge(fixed, "appointment_found", target=old["target"]))  # one part of many
    assert finding.group == "suggested" and finding.card_agrees()
    finding.put(with_edge(fixed, "moved", target="goodbye"))  # one the fix had added
    assert finding.group == "suggested"
    finding.put(with_edge(fixed, "moved", requires=[]))
    assert finding.group == "suggested"
    finding.put(fixed)
    assert finding.group == "watching"


def test_calls_count_on_a_reworded_version_and_not_on_one_with_the_old_route(finding):
    finding.fix()
    old = next(t for n in finding.before["nodes"] for t in n["edges"] if t["function"] == "appointment_found")
    finding.put(with_edge(finding.after, "appointment_found", target=old["target"]))
    assert finding.save() == 3  # applying it made version 2
    finding.put(reworded(finding.after))
    assert finding.save() == 4
    new_calls(4, broken=4, version=3, name="old-route")
    new_calls(2, version=4, name="reworded")
    out = finding.look()
    assert (out["group"], out["since_fix"]) == ("watching", {"calls": 2, "again": 0})


def test_the_check_a_fix_was_made_for_decides_whether_it_is_in(finding):
    finding.fix()
    before, after = copy.deepcopy(finding.before), copy.deepcopy(finding.after)
    for config in (before, after):
        config["guidelines"][0]["checks"].append(MOVE_RULE)
    fix = Proposal(agent_id=CLINIC, kind="graph", title="Fix", base_config=before, config=after)
    rule = [MOVE_RULE["id"]]
    old = next(t for n in before["nodes"] for t in n["edges"] if t["function"] == "appointment_found")
    another_way = with_edge(after, "new_day", description="Any day.", requires=["find_open_slots"])
    assert proposals.is_in(fix, after, rule) and not proposals.is_in(fix, before, rule)
    assert proposals.is_in(fix, reworded(after), rule)
    assert not proposals.is_in(fix, with_edge(after, "appointment_found", target=old["target"]), rule)
    # The route was edited and still keeps the check. Without a check to ask, that is no longer the fix.
    assert proposals.is_in(fix, another_way, rule) and not proposals.is_in(fix, another_way)
    # A check that the fix didn't make hold says nothing about it.
    assert not proposals.is_in(fix, another_way, ["rule_booked"])


def test_a_fix_that_is_only_wording_goes_by_its_wording(finding):
    before = finding.draft()
    after = copy.deepcopy(before)
    for step in after["nodes"][:2]:
        step["task_messages"][0]["content"] += " Ask one thing at a time."
    fix = Proposal(agent_id=CLINIC, kind="graph", title="Fix", base_config=before, config=after)
    one = copy.deepcopy(after)
    one["nodes"][0] = copy.deepcopy(before["nodes"][0])
    assert proposals.is_in(fix, after) and proposals.is_in(fix, one) and not proposals.is_in(fix, before)


def test_only_calls_on_versions_with_the_fix_count(finding):
    finding.fix()
    fixed = finding.after
    finding.put({**finding.before, "persona": "Be brief."})
    assert finding.save() == 3  # newer than the fix, and without it
    new_calls(5, broken=5, version=3, name="undone")
    out = finding.look()
    assert (out["group"], out["came_back"]) == ("suggested", False)
    assert out["since_fix"] == {"calls": 0, "again": 0}
    finding.put(fixed)
    new_calls(findings.ENOUGH_NEW_CALLS, version=3, name="undone-good")
    out = finding.look()
    assert (out["group"], out["since_fix"]) == ("watching", {"calls": 0, "again": 0})
    assert finding.save() == 4
    new_calls(2, version=4, name="with-it")
    assert finding.look()["since_fix"] == {"calls": 2, "again": 0}


def test_undoing_a_fix_reopens_it_and_going_forward_again_watches_it(finding):
    """Each of them makes a version, and only those with the fix count."""
    finding.fix()  # version 2
    new_calls(3, version=2, name="with-it")
    assert finding.look()["since_fix"] == {"calls": 3, "again": 0} and finding.group == "watching"
    fix = finding.now()["fix"]["id"]
    out = finding.client.post(f"/api/proposals/{fix}/undo").json()
    assert (out["version"]["number"], out["version"]["message"]) == (3, "Back to v1")
    assert finding.group == "suggested" and finding.card_agrees()
    new_calls(4, broken=4, version=3, name="undone")
    out = finding.look()
    assert (out["group"], out["came_back"], out["since_fix"]) == ("suggested", False, {"calls": 3, "again": 0})
    out = finding.client.post(f"/api/agents/{CLINIC}/versions/2/restore").json()
    assert out["version"]["number"] == 4 and finding.group == "watching"
    new_calls(1, broken=1, version=4, name="again")
    assert (finding.look()["group"], finding.now()["came_back"]) == ("suggested", True)


def test_dismissed_is_for_good(finding):
    finding.say("dismissed")
    new_calls(5, broken=5, version=1)
    assert finding.look()["group"] == "dismissed"


def test_dismissing_doesnt_stop_the_run(finding, monkeypatch):
    class Slow:
        async def run(self, turn):
            import asyncio

            await asyncio.sleep(30)
            yield None

    monkeypatch.setattr(chats, "_runtime", Slow())
    chat_id = finding.client.post(f"/api/findings/{finding.id}/investigate").json()["chat"]["id"]
    assert finding.group == "investigating"
    assert finding.say("dismissed") == "dismissed"
    assert finding.client.get(f"/api/chats/{chat_id}").json()["chat"]["run"]["status"] == "running"
    assert finding.say("open") == "investigating"
    finding.client.post(f"/api/chats/{chat_id}/stop")


def test_no_longer_found_is_not_resolved(finding):
    was = finding.now()
    draft = finding.draft()
    without = json.loads(json.dumps(draft))
    next(g for g in without["guidelines"] if g["id"] == "gl_booked")["checks"] = []
    finding.put(without)
    gone = finding.look()
    assert (gone["group"], gone["closed_by"]) == ("resolved", "not_found")
    assert (gone["count"], gone["calls"], gone["versions"]) == (was["count"], was["calls"], was["versions"])
    finding.put(draft)
    back = finding.look()
    assert (back["group"], back["came_back"]) == ("suggested", False)


def test_watching_without_calls_yet(finding):
    finding.fix()
    finding.save()
    now = finding.look()
    assert (now["group"], now["since_fix"]) == ("watching", {"calls": 0, "again": 0})


def test_a_check_alone_fixes_nothing(finding):
    with session_scope() as s:
        config = store.config_at(s, CLINIC, "draft")
        more = {**config, "guidelines": []}
        row = Proposal(agent_id=CLINIC, chat_id="c", kind="change", base_revision=1, base_config=config, config=more)
        s.get(Finding, finding.id).chat_id = "c"
        s.flush()
        assert findings.on_applied(s, [row]) == []
    assert finding.group == "suggested"


def test_what_the_page_needs(finding):
    new_calls(4, broken=1, version=1, name="more")
    finding.put({**finding.draft(), "persona": "Be brief."})
    finding.look()
    assert finding.save() == 2
    page = finding.client.get(f"/api/agents/{CLINIC}/findings").json()
    assert page["newest_version"] == 1  # version 2 has no calls yet
    now = finding.now()
    assert now["versions"] == [{"number": 1, "calls": now["count"], "of": now["of"]}] and now["fix"] is None
    finding.propose()
    fix = finding.now()["fix"]
    assert {k: fix[k] for k in ("title", "state", "calls", "runs", "on_older_draft")} == {
        "title": "Fix",
        "state": "ready",
        "calls": "not_run",
        "runs": 0,
        "on_older_draft": False,
    }


# ---- titles --------------------------------------------------------------------------------


def atom(kind: str, ref: str) -> Atom:
    return Atom(kind=kind, ref=ref)


def test_titles_say_what_went_wrong():
    booked, cancelled = atom("side_effect", "appointment_booked"), atom("side_effect", "appointment_cancelled")
    move, desk = atom("transition", "t"), atom("step", "s")
    config = AgentConfig.from_dict(
        {
            "name": "A",
            "initial_node": "greeting",
            "nodes": [
                {"id": "g", "name": "greeting", "edges": [{"id": "t", "function": "move_it", "target": "front_desk"}]},
                {"id": "s", "name": "front_desk", "end": True},
            ],
        }
    )

    def title(type_: str, **kw) -> str:
        return when_broken(Rule(id="r", text="As written.", type=type_, **kw), config)

    assert title("before", a=[booked, move], b=[cancelled]) == "Appointment cancelled before one was booked"
    assert title("never_after", a=[desk], b=[booked]) == "Appointment booked after the call reached front_desk"
    assert title("max_retries", a=[move], max=2) == "move_it more than 2 times"
    assert title("leads_to", a=[move], b=[desk]) == "move_it, but the call never reached front_desk"
    assert title("leads_to", a=[move], b=[cancelled], when=[booked]) == "Appointment booked, but none was cancelled"
    assert title("leads_to", a=[move], b=[cancelled]) == "move_it, but no appointment was cancelled"
    failed = atom("tool_failed", "lookup_patient")
    assert title("leads_to", a=[failed], b=[atom("tool_ok", "find_slots")]) == (
        "lookup_patient failed, but find_slots never worked"
    )
    assert title("before", a=[], b=[booked]) == "As written."  # not finished


def test_findings_from_an_older_app(finding):
    """A finding of an unknown kind is not shown, and the rest gets today's title without checking the calls again."""
    before = finding.now()
    with session_scope() as s:
        s.get(Finding, finding.id).title = "Its guideline"
        for state in s.query(FindingState):
            s.delete(state)
        s.add(Finding(id="f_old", agent_id=CLINIC, detector="rare_path", key="rare_path:x", title="A rare path"))
        s.flush()
        findings.name_again(s, CLINIC)
        assert "A rare path" not in [f.title for f in findings.list_for(s, CLINIC)]
    assert {k: v for k, v in finding.now().items()} == before
    assert "f_old" not in [f["id"] for f in detect(finding.client)]
    with session_scope() as s:
        assert s.get(Finding, "f_old") is not None  # left alone
