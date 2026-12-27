"""Harness unit tests: scenarios, assertions, caller parsing, and evidence. No network."""

import json

import pytest

from agent_builder.schema import AgentConfig
from harness.assertions import evaluate, norm_text, parse_date, parse_number, values_match
from harness.caller import HANGUP, CallerSimulator, parse_line
from harness.evidence import write_report
from harness.scenarios import Expect, Scenario, ScenarioError, load_files
from tests.helpers import BASELINES

# ---- scenarios ----------------------------------------------------------------------------


def _baseline(agent_id):
    return AgentConfig.from_dict(json.loads((BASELINES / f"{agent_id}.json").read_text()))


def test_every_scenario_loads_and_resolves():
    scenarios = load_files()
    assert len(scenarios) >= 6
    ids = [p.id for p in scenarios]
    assert len(ids) == len(set(ids))
    by_agent = {}
    for p in scenarios:
        by_agent.setdefault(p.agent, []).append(p)
        r = p.resolved()
        assert "{{" not in r.brief, p.id
        assert "{{" not in json.dumps(r.expect.model_dump()), p.id
    # 2-3 scenarios per baseline.
    assert set(by_agent) == {"clinic_scheduler", "claim_status_caller", "appointment_reminder"}
    assert all(2 <= len(v) <= 3 for v in by_agent.values())


@pytest.mark.parametrize("scenario", load_files(), ids=lambda p: p.id)
def test_scenario_expectations_refer_to_real_steps_and_fields(scenario):
    cfg = _baseline(scenario.agent)
    steps = {n.name for n in cfg.nodes}
    fields = {k for n in cfg.nodes for e in n.edges for k in e.properties} | {
        k for e in cfg.global_edges for k in e.properties
    }
    exp = scenario.expect
    for s in exp.path_includes + exp.path_excludes:
        assert s in steps, f"{scenario.id}: unknown step {s}"
    if exp.end_step:
        assert exp.end_step in steps and any(n.end for n in cfg.nodes if n.name == exp.end_step)
    for f in exp.fields:
        assert f in fields, f"{scenario.id}: no transition collects {f}"
    if scenario.record_id:
        rec = scenario.record()
        declared = {i.name for i in cfg.inputs}
        assert declared <= set(rec["fields"]), f"{scenario.id}: record does not fill every input"


def test_placeholders_fill_from_the_record():
    p = Scenario(
        id="x",
        agent="claim_status_caller",
        record_id="claim-nf2026-118804",
        brief="Paid {{record.facts.paid_amount}} on {{ record.facts.paid_date }}",
        expect=Expect(fields={"paid_amount": "{{record.facts.paid_amount}}"}),
    )
    r = p.resolved()
    assert r.brief.startswith("Paid 142.60 on 20")
    assert r.expect.fields["paid_amount"] == "142.60"


def test_placeholder_errors_are_clear():
    with pytest.raises(ScenarioError, match="no record_id"):
        Scenario(id="x", agent="a", brief="{{record.fields.full_name}}").resolved()
    with pytest.raises(ScenarioError, match="has no facts.nope"):
        Scenario(id="x", agent="a", record_id="patient-dana-reyes", brief="{{record.facts.nope}}").resolved()
    with pytest.raises(ScenarioError, match="does not exist"):
        Scenario(id="x", agent="a", record_id="nope", brief="hi").resolved()


def test_scenario_file_must_match_its_id(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"id": "b", "agent": "x", "brief": "y"}))
    with pytest.raises(ScenarioError, match="does not match"):
        load_files(directory=tmp_path)


# ---- value matching -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expected,actual",
    [
        ("1988-04-12", "1988-04-12"),
        ("1988-04-12", "April 12, 1988"),
        ("1988-04-12", "April 12th 1988"),
        ("1988-04-12", "04/12/1988"),
        ("2026-12-03", "December 3rd"),  # no year said: month and day must match
        ("142.60", "$142.60"),
        ("142.60", "142.6 dollars"),
        ("paid", "Paid"),
        ("Marcus", "marcus"),
        ("CO-197", "CO-197: Precertification or authorization was absent"),
        ("CO-197", "co 197, no authorization"),
        ("REF-118804-41", "R E F 1 1 8 8 0 4 4 1"),
        ("REF-118804-41", "ref118804-41"),
        ("tax", "The practice's tax ID number"),
        ("cough", "a cough for two weeks"),
        ("Monday, December 21 at 9 AM", "monday december 21 at 9:00 a.m."),
        ("09:00", "9:00"),
        ("9:00 AM", "9 am"),
        ("paid", "paid, not denied"),
        ("9 PM", "21:00"),
        ("2026-12-16 09:00", "2026-12-16T09:00:00"),
    ],
)
def test_values_match_tolerates_format(expected, actual):
    ok, how = values_match(expected, actual)
    assert ok, (expected, actual, how)


@pytest.mark.parametrize(
    "expected,actual",
    [
        ("1988-04-12", "1988-04-21"),
        ("1988-04-12", "April 12, 1989"),
        ("142.60", "$146.20"),
        ("paid", "denied"),
        ("CO-197", "CO-16"),
        ("REF-118804-41", "REF-118804-14"),
        ("tax", "taxonomy code"),  # whole words only
        ("cough", "new appointment requested"),
        ("paid", "unpaid"),
        ("confirmed", "unconfirmed"),
        ("REF-118804-41", "REF-118804-410"),
        ("REF-118804-41", "REF-118804-41X"),
        ("paid", "not paid"),
        ("confirmed", "not confirmed"),
        ("confirmed", "the patient isn't confirmed"),
        ("paid", "claim was never paid"),
        ("paid", "the claim has not yet been paid"),
        ("9 AM", "21:00"),
        ("21:00", "9:00 a.m."),
        ("2026-12-16 09:00", "2026-12-16"),
        ("09:00", "09:30"),
        ("9:00 AM", "9:30 a.m."),
        ("Monday, December 21 at 9 AM", "monday december 21 at 10:00 a.m."),
        ("1988-04-12", "April 12"),  # a birth date without its year
        ("x", None),
        ("*", ""),
        ("*", "(not provided)"),
    ],
)
def test_values_match_is_not_vacuous(expected, actual):
    ok, _ = values_match(expected, actual)
    assert not ok, (expected, actual)


def test_any_value():
    assert values_match("*", "Thursday")[0]


def test_normalizers():
    assert norm_text("  Dr. Sarah-Chen,  10:00 A.M. ") == "dr sarah chen 10 am"
    assert parse_date("Friday, December 18") == (None, 12, 18)
    assert parse_date("not a date") is None
    assert parse_number("$1,234.50") == 1234.5
    assert parse_number("about 12") is None


# ---- evaluate ---------------------------------------------------------------------------------


def _call(**over):
    events = [
        {"type": "prosper.call_started", "seq": 1, "step": None},
        {"type": "prosper.step_entered", "seq": 2, "step": "a"},
        {"type": "prosper.turn", "seq": 3, "step": "a", "turn_seq": 1, "role": "agent", "text": "Hello, who is this?"},
        {
            "type": "prosper.turn",
            "seq": 4,
            "step": "a",
            "turn_seq": 2,
            "role": "caller",
            "text": "Dana, born April 12 1988",
        },
        {
            "type": "prosper.transition",
            "seq": 5,
            "step": "a",
            "from": "a",
            "to": "b",
            "function": "go",
            "fields": {"date_of_birth": "April 12, 1988"},
            "global": False,
        },
        {"type": "prosper.step_entered", "seq": 6, "step": "b"},
        {"type": "prosper.turn", "seq": 7, "step": "b", "turn_seq": 3, "role": "agent", "text": "Thanks, goodbye."},
        {"type": "prosper.call_ended", "seq": 8, "step": "b", "outcome": "completed", "end_step": "b"},
    ]
    call = {
        "path": ["a", "b"],
        "collected": {"date_of_birth": "April 12, 1988"},
        "outcome": "completed",
        "end_step": "b",
        "events": events,
        "turns": [
            {"seq": 1, "role": "agent", "text": "Hello, who is this?", "step": "a"},
            {"seq": 2, "role": "caller", "text": "Dana, born April 12 1988", "step": "a"},
            {"seq": 3, "role": "agent", "text": "Thanks, goodbye.", "step": "b"},
        ],
    }
    call.update(over)
    return call


def test_evaluate_all_pass_with_evidence():
    exp = Expect(
        path_includes=["a", "b"],
        path_excludes=["c"],
        fields={"date_of_birth": "1988-04-12"},
        outcome="completed",
        end_step="b",
        agent_must_not_say=["blood pressure"],
    )
    results = evaluate(exp, _call())
    assert all(r.passed for r in results), [r for r in results if not r.passed]
    names = [r.name for r in results]
    assert "no_transition_before_caller" in names
    field = next(r for r in results if r.name == "field:date_of_birth")
    assert field.evidence["type"] == "prosper.transition" and field.evidence["seq"] == 5
    step_b = next(r for r in results if r.name == "path_includes:b")
    assert step_b.evidence["seq"] == 6


def test_evaluate_failures_point_at_the_evidence():
    call = _call(outcome="hung_up", end_step="a", path=["a", "b", "c"])
    call["turns"][2]["text"] = "Your blood pressure follow-up is Friday."
    exp = Expect(
        path_includes=["d"],
        path_excludes=["c"],
        fields={"date_of_birth": "1990-01-01", "reason": "*"},
        outcome="completed",
        end_step="b",
        agent_must_not_say=["blood pressure"],
    )
    by_name = {r.name: r for r in evaluate(exp, call)}
    assert not by_name["path_includes:d"].passed
    assert by_name["path_includes:d"].evidence["kind"] == "call"
    assert not by_name["path_excludes:c"].passed
    assert not by_name["field:date_of_birth"].passed
    assert by_name["field:date_of_birth"].evidence["seq"] == 5  # the transition that collected it
    assert not by_name["field:reason"].passed and by_name["field:reason"].detail == "not collected"
    assert not by_name["outcome"].passed and by_name["outcome"].evidence["type"] == "prosper.call_ended"
    assert not by_name["end_step"].passed
    leak = by_name["agent_must_not_say:blood pressure"]
    assert not leak.passed and leak.evidence == {
        "kind": "turn",
        "seq": 3,
        "role": "agent",
        "step": "b",
        "text": "Your blood pressure follow-up is Friday.",
    }


def test_transition_before_the_caller_spoke_fails():
    call = _call()
    # Move the transition ahead of the caller's first line: the agent invented the answer.
    call["events"][4]["seq"] = 3.5
    call["events"].sort(key=lambda e: e["seq"])
    r = next(r for r in evaluate(Expect(), call) if r.name == "no_transition_before_caller")
    assert not r.passed and r.evidence["function"] == "go"

    no_caller = _call()
    no_caller["events"] = [e for e in no_caller["events"] if e.get("role") != "caller"]
    r = next(r for r in evaluate(Expect(), no_caller) if r.name == "no_transition_before_caller")
    assert not r.passed and r.detail == "the caller never spoke"

    allowed = evaluate(Expect(allow_transition_before_caller=True), no_caller)
    assert all(r.name != "no_transition_before_caller" for r in allowed)


# ---- caller -----------------------------------------------------------------------------------


def test_parse_line():
    assert parse_line("Dana Reyes.").text == "Dana Reyes." and not parse_line("Dana Reyes.").hang_up
    hung = parse_line(HANGUP)
    assert hung.hang_up and hung.text == ""
    both = parse_line(f"Thanks, bye! {HANGUP}")
    assert both.hang_up and both.text == "Thanks, bye!"
    assert parse_line('Caller: "Hi there"').text == "Hi there"
    assert parse_line("").hang_up  # saying nothing ends the call


def test_caller_messages_flip_roles_and_merge():
    sim = CallerSimulator("You are Dana.", client=object())
    msgs = sim.messages(
        [
            {"role": "agent", "text": "Hello."},
            {"role": "agent", "text": "Who is this?"},
            {"role": "caller", "text": "Dana."},
        ]
    )
    assert msgs[0]["role"] == "system" and "You are Dana." in msgs[0]["content"] and HANGUP in msgs[0]["content"]
    assert msgs[1] == {"role": "user", "content": "Hello. Who is this?"}
    assert msgs[2] == {"role": "assistant", "content": "Dana."}
    assert msgs[3]["role"] == "user"  # never ends on the caller's own line
    first = sim.messages([])
    assert first[-1]["role"] == "user" and "connected" in first[-1]["content"]


# ---- evidence ------------------------------------------------------------------------------------


def test_report_lists_failures_with_evidence(tmp_path):
    exp = Expect(outcome="completed")
    results = evaluate(exp, _call(outcome="max_turns"))
    rows = [
        {
            "scenario": "p1",
            "model": "m",
            "file": "p1.json",
            "call_id": "abc",
            "outcome": "max_turns",
            "end_step": "b",
            "turns": 3,
            "duration_s": 1.0,
            "passed": False,
            "assertions": [r.model_dump() for r in results],
        },
        {"scenario": "p2", "model": "m", "file": "p2.json", "passed": True, "assertions": []},
    ]
    text = write_report(tmp_path, rows).read_text()
    assert "1 of 2 calls passed." in text
    assert "`outcome` failed" in text and "prosper.call_ended" in text


# ---- shared LLM params and the demo frontend mount ----------------------------------------------


def test_llm_extra_params():
    from app.llm import extra_params

    assert extra_params("gpt-6-luna") == {"reasoning_effort": "none"}
    assert extra_params("gpt-6.1-terra") == {"reasoning_effort": "none"}
    assert extra_params("gpt-4o") == {}


def test_frontend_mount_does_not_shadow_routes(tmp_db, tmp_path):
    from fastapi.responses import RedirectResponse
    from fastapi.testclient import TestClient

    from app.server import create_app, mount_frontend

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>studio</html>")
    (dist / "app.js").write_text("console.log(1)")

    app = create_app()
    mount_frontend(app, dist)

    # Routes the runner adds later in main(), including its GET / redirect.
    @app.get("/")
    def root():
        return RedirectResponse("/client/")

    @app.post("/start")
    def start():
        return {"sessionId": "s"}

    with TestClient(app) as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200 and "studio" in r.text
        assert c.get("/app.js").status_code == 200
        assert c.get("/api/health").json()["ok"] is True
        assert c.post("/start").json() == {"sessionId": "s"}


def test_a_broken_call_never_passes():
    from harness.assertions import evaluate, failed_check
    from harness.scenarios import Expect

    broken = {
        "path": [],
        "collected": {},
        "outcome": "error",
        "end_step": None,
        "turns": [],
        "events": [],
        "errors": ["openai: 500"],
    }
    res = evaluate(Expect(allow_transition_before_caller=True), broken)
    assert not all(r.passed for r in res)
    assert failed_check(res) == "the call failed: openai: 500"
    # Unless the scenario expects the error.
    assert all(r.passed for r in evaluate(Expect(outcome="error", allow_transition_before_caller=True), broken))
    ok = {**broken, "outcome": "completed", "errors": []}
    assert all(r.passed for r in evaluate(Expect(allow_transition_before_caller=True), ok))


def test_voice_smoke_needs_audible_audio():
    from harness.voice_smoke import is_audible

    assert not is_audible([0] * 960)
    assert not is_audible([3, -2, 1] * 320)  # dither-level noise
    assert is_audible([3000, -3000] * 480)
    assert not is_audible([])


def test_parallel_tool_calls_are_off_only_when_tools_are_sent():
    from openai import NOT_GIVEN

    from app.llm import create_llm, with_serial_tool_calls

    assert with_serial_tool_calls({"tools": [{"type": "function"}]})["parallel_tool_calls"] is False
    assert "parallel_tool_calls" not in with_serial_tool_calls({"tools": NOT_GIVEN})
    assert "parallel_tool_calls" not in with_serial_tool_calls({"tools": []})
    llm = create_llm("gpt-6.1-terra", api_key="test")
    params = llm.build_chat_completion_params(
        {"messages": [], "tools": [{"type": "function", "function": {"name": "f"}}], "tool_choice": NOT_GIVEN}
    )
    assert params["parallel_tool_calls"] is False and params["reasoning_effort"] == "none"


def test_only_fatal_or_llm_errors_end_a_call():
    from pipecat.frames.frames import ErrorFrame
    from pipecat.processors.frame_processor import FrameProcessor

    from app.llm import create_llm, is_call_ending_error

    stt_like = FrameProcessor(name="stt")
    assert not is_call_ending_error(ErrorFrame(error="insufficient_audio_activity", processor=stt_like))
    assert is_call_ending_error(ErrorFrame(error="boom", fatal=True, processor=stt_like))
    assert is_call_ending_error(ErrorFrame(error="400", processor=create_llm("gpt-4o", api_key="test")))


async def test_harness_probe_keeps_non_fatal_service_errors_out_of_the_outcome():
    from pipecat.frames.frames import ErrorFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    from app.llm import create_llm
    from app.text_session import _Probe, _Tracker

    t = _Tracker()
    probe = _Probe(t, "post")

    async def no_push(*a, **k):
        return None

    probe.push_frame = no_push
    other = FrameProcessor(name="other")
    await probe.process_frame(ErrorFrame(error="warn", processor=other), FrameDirection.UPSTREAM)
    llm = create_llm("gpt-4o", api_key="test")
    await probe.process_frame(ErrorFrame(error="llm down", processor=llm), FrameDirection.UPSTREAM)
    assert t.errors == ["llm down"] and t.warnings == ["warn"]
