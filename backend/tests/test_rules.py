"""Rules: one format, checked on the graph and over calls. The two checkers are tested against each other."""

import random

import pytest

from agent_builder import AgentConfig
from agent_builder.diff import diff
from agent_builder.rules import check_graph, check_trace, how_it_breaks
from agent_builder.schema import Rule
from agent_builder.validation import validate
from mocks.tools import TOOLS
from tests.helpers import BASELINES, import_calls, load, minimal

OK_RESULT = {name: {tool.success_key: True} for name, tool in TOOLS.items()}


def atom(kind, ref):
    return {"kind": kind, "ref": ref}


def rule(type_, a, b=(), **kw) -> Rule:
    """Atoms as (kind, ref) pairs."""
    kw.setdefault("when", [])
    kw["when"] = [atom(*x) for x in kw["when"]]
    return Rule.model_validate(
        {"id": "r", "text": "t", "type": type_, "a": [atom(*x) for x in a], "b": [atom(*x) for x in b], **kw}
    )


def edge(fn, target, **kw):
    return {"id": f"tr_{fn}", "function": fn, "description": "", "target": target, **kw}


def node(name, *edges, tools=(), end=False):
    return {"id": f"s_{name}", "name": name, "edges": list(edges), "tools": list(tools), "end": end}


def shop(requires=()) -> AgentConfig:
    """ask -> pick (books, cancels) -> done, with a way back and a global to a person."""
    return AgentConfig.from_dict(
        {
            "name": "Shop",
            "initial_node": "ask",
            "nodes": [
                node(
                    "ask",
                    edge("move", "pick", properties={"day": {}, "note": {}}, required=["day"]),
                    edge("new", "pick"),
                ),
                node(
                    "pick",
                    edge("chosen", "done", requires=list(requires)),
                    edge("back", "ask"),
                    tools=["book_appointment", "cancel_appointment"],
                ),
                node("done", end=True),
                node("person", end=True),
            ],
            "global_edges": [edge("help", "person")],
        }
    )


BOOKED, CANCELLED = ("side_effect", "appointment_booked"), ("side_effect", "appointment_cancelled")
MOVE, NEW, CHOSEN = ("transition", "tr_move"), ("transition", "tr_new"), ("transition", "tr_chosen")
GOOD = {"endings": "good", "good_endings": ["s_done"]}


class Tape:
    """Records a walk as the flat messages a call has."""

    def __init__(self, config):
        self.config, self.events = config, []
        self.nodes = {n.name: n for n in config.nodes}

    def add(self, type_, **data):
        self.events.append({"type": f"prosper.{type_}", "seq": len(self.events) + 1, **data})

    def enter(self, step):
        self.step = step
        self.add("step_entered", step=step)

    def tool(self, name, ok):
        self.add("tool_call", tool=name, args={})
        self.add("tool_result", tool=name, result=OK_RESULT[name] if ok else {"error": "no"})
        if ok and TOOLS[name].side_effect:
            self.add("side_effect", tool=name, kind=TOOLS[name].side_effect)

    def take(self, e, fields):
        self.add("transition", transition_id=e.id, function=e.function, fields={f: "x" for f in fields})
        self.enter(e.target)

    def judge(self, r):
        return check_trace(r, self.events, self.config, {"outcome": "completed", "end_step": self.step})


def replay(config, path, optional: bool) -> Tape:
    tape = Tape(config)
    tape.enter(path[0]["name"])
    edges = {e.id: e for n in config.nodes for e in n.edges} | {e.id: e for e in config.global_edges}
    for hop in path[1:]:
        if hop["kind"] == "tool":
            tape.tool(hop["name"], hop["ok"])
        elif hop["kind"] == "transition":
            e = edges[hop["id"]]
            tape.take(e, e.properties if optional else e.required)
    return tape


def random_walk(config, rng) -> Tape:
    """A call as the runtime allows it, whatever the model does, until an end step (or too long)."""
    tape = Tape(config)
    tape.enter(config.initial_node)
    done: set = set()
    for _ in range(60):
        n = tape.nodes[tape.step]
        moves = [("tool", t, ok) for t in n.tools for ok in (True, False)]
        if n.end and (not moves or rng.random() < 0.7):
            return tape
        if not n.end:
            edges = [e for e in n.edges if set(e.requires) <= done] + list(config.global_edges)
            moves += [("edge", e, None) for e in edges] * 2
        kind, what, ok = rng.choice(moves)
        if kind == "tool":
            tape.tool(what, ok)
            done |= {what} if ok else set()
        else:
            tape.take(what, [f for f in what.properties if f in what.required or rng.random() < 0.5])
            done = set()
    return tape


SHOP_RULES = {
    "before, side effect then transition": rule("before", [BOOKED], [CHOSEN]),
    "before, field first": rule("before", [("field", "day")], [CHOSEN]),
    "before, optional field": rule("before", [("field", "note")], [("step", "s_pick")]),
    "before, optional field second": rule("before", [("tool_called", "book_appointment")], [("field", "note")]),
    "before, step": rule("before", [("step", "s_ask")], [("step", "s_done")]),
    "before, either": rule("before", [MOVE, NEW], [CHOSEN]),
    "before, failure": rule("before", [("tool_failed", "book_appointment")], [CHOSEN]),
    "max 1": rule("max_retries", [("transition", "tr_back")], max=1),
    "max start": rule("max_retries", [("step", "s_ask")], max=0),
    "max end": rule("max_retries", [("step", "s_done")], max=1),
    "never after": rule("never_after", [CANCELLED], [BOOKED]),
    "never after, across steps": rule("never_after", [CHOSEN], [("step", "s_ask")]),
    "never after, field": rule("never_after", [("field", "note")], [("transition", "tr_back")]),
    "never after itself": rule("never_after", [MOVE], [MOVE]),
    "leads, any": rule("leads_to", [MOVE], [CANCELLED]),
    "leads, good": rule("leads_to", [MOVE], [CANCELLED], **GOOD),
    "leads, when": rule("leads_to", [MOVE], [CANCELLED], when=[BOOKED]),
    "leads, when, good": rule("leads_to", [MOVE], [CANCELLED], when=[BOOKED], **GOOD),
    "leads to a step": rule("leads_to", [CHOSEN], [("step", "s_done")]),
}
GRAPHS = {"open": shop(), "gated": shop(["book_appointment"]), "both": shop(["book_appointment", "cancel_appointment"])}


@pytest.mark.parametrize("graph", GRAPHS)
@pytest.mark.parametrize("name", SHOP_RULES)
def test_the_graph_check_agrees_with_calls(graph, name):
    """Enforced: no walk the runtime allows breaks it. Not enforced: the path given really breaks it."""
    config, r = GRAPHS[graph], SHOP_RULES[name]
    found = check_graph(r, config)
    walks = [random_walk(config, random.Random(i)).judge(r).status for i in range(400)]
    if found.status == "enforced":
        assert "violated" not in walks
        assert found.path == []
    else:
        assert found.status == "not_enforced" and found.reason
        judged = {replay(config, found.path, optional).judge(r).status for optional in (True, False)}
        assert "violated" in judged, (found.path, judged)
    if found.never_triggers:
        assert set(walks) == {"not_triggered"}


def test_the_agreement_test_sees_both_answers():
    seen = {check_graph(r, c).status for r in SHOP_RULES.values() for c in GRAPHS.values()}
    assert seen == {"enforced", "not_enforced"}


def test_requires_is_what_makes_a_rule_enforced():
    r = SHOP_RULES["before, side effect then transition"]
    before = check_graph(r, GRAPHS["open"])
    assert before.status == "not_enforced"
    assert [h["name"] for h in before.path] == ["ask", "move", "pick", "chosen", "done"]
    assert check_graph(r, GRAPHS["gated"]).status == "enforced"


def test_the_shortest_path_names_tools_only_when_they_matter():
    path = check_graph(SHOP_RULES["leads, when, good"], GRAPHS["open"]).path
    assert [(h["kind"], h["name"]) for h in path] == [
        ("step", "ask"),
        ("transition", "move"),
        ("step", "pick"),
        ("tool", "book_appointment"),
        ("transition", "chosen"),
        ("step", "done"),
    ]
    assert path[3]["ok"] is True and path[3]["step_id"] == "s_pick"


def test_enforced_because_it_never_starts_says_so():
    r = rule("before", [BOOKED], [("tool_ok", "lookup_claim")])  # no step offers that tool
    found = check_graph(r, shop())
    assert found.status == "enforced" and found.never_triggers


def test_always_reachable_ignores_global_exits():
    to = lambda step: rule("always_reachable", [("step", step)])  # noqa: E731
    assert check_graph(to("s_done"), shop()).status == "enforced"
    found = check_graph(to("s_person"), shop())  # only the global goes there
    assert (
        found.status == "not_enforced" and found.path[-1]["name"] == "ask" and "apart from the global" in found.reason
    )
    trap = shop().to_dict()
    trap["nodes"].append(node("loop", edge("again", "loop")))
    trap["nodes"][1]["edges"].append(edge("trap", "loop"))
    found = check_graph(to("s_done"), AgentConfig.from_dict(trap))
    assert [h["name"] for h in found.path] == ["ask", "move", "pick", "trap", "loop"]


# ---- rules that cannot be checked ----------------------------------------------------------


def with_rules(*rules, guidelines=({"id": "g", "text": "Line."},)):
    doc = shop().to_dict()
    doc["guidelines"] = [{**g, "checks": [r.model_dump(mode="json") for r in rules]} for g in guidelines]
    return AgentConfig.from_dict(doc)


def rule_codes(config):
    return [(p.code, p.severity) for p in validate(config) if p.code.startswith("rule_")]


@pytest.mark.parametrize(
    "gone",
    [("step", "s_nope"), ("transition", "tr_nope"), ("tool_ok", "nope"), ("field", "nope"), ("side_effect", "nope")],
)
def test_a_rule_about_something_deleted_is_reported_broken(gone):
    r = rule("before", [gone], [CHOSEN], guideline_id="g")
    found = check_graph(r, shop())
    assert found.status == "broken" and gone[1] in found.reason
    assert rule_codes(with_rules(r)) == [("rule_broken", "warning")]


def test_deleting_a_step_breaks_its_rule_and_keeps_it_in_the_document():
    config = with_rules(rule("max_retries", [("step", "s_done")], max=1, guideline_id="g"))
    assert rule_codes(config) == []
    doc = config.to_dict()
    doc["nodes"] = [n for n in doc["nodes"] if n["name"] != "done"]
    after = AgentConfig.from_dict(doc)
    assert len(after.rules) == 1 and rule_codes(after) == [("rule_broken", "warning")]


def test_renaming_a_step_does_not_break_its_rule():
    doc = with_rules(rule("before", [("step", "s_ask")], [("step", "s_done")], guideline_id="g")).to_dict()
    doc["nodes"][2]["name"] = "finished"
    doc["nodes"][1]["edges"][0]["target"] = "finished"
    after = AgentConfig.from_dict(doc)
    assert rule_codes(after) == [] and check_graph(after.rules[0], after).status == "enforced"


@pytest.mark.parametrize(
    "r",
    [
        rule("before", [BOOKED]),
        rule("max_retries", [CHOSEN]),
        rule("leads_to", [MOVE], [CANCELLED], endings="good"),
        rule("always_reachable", [MOVE]),
        rule("before", [], [CHOSEN]),
    ],
    ids=["no b", "no max", "no good endings", "not a step", "no a"],
)
def test_incomplete_rules_are_not_checkable(r):
    assert check_graph(r, shop()).status == "not_checkable"
    assert check_trace(r, [], shop(), None).status == "not_checkable"
    assert ("rule_incomplete", "warning") in rule_codes(with_rules(r))


def test_a_check_belongs_to_the_line_it_is_under():
    config = with_rules(rule("before", [BOOKED], [CHOSEN], guideline_id="somewhere else"))
    assert config.rules[0].guideline_id == "g" and rule_codes(config) == []


# ---- calls ---------------------------------------------------------------------------------


def test_a_running_call_is_pending_not_broken():
    tape = Tape(shop())
    tape.enter("ask")
    tape.take(tape.nodes["ask"].edges[0], ["day"])
    r = SHOP_RULES["leads, any"]
    assert check_trace(r, tape.events, tape.config, None).status == "pending"
    found = check_trace(r, tape.events, tape.config, {"outcome": "hung_up", "end_step": "pick"})
    assert found.status == "violated" and found.seq == 2 and "taking move" in found.reason
    # A rule about good endings does not judge a caller who hung up.
    good = SHOP_RULES["leads, good"]
    assert check_trace(good, tape.events, tape.config, {"outcome": "hung_up", "end_step": "pick"}).status == (
        "not_triggered"
    )


def test_a_call_from_a_version_without_the_step_is_not_blamed():
    r = rule("leads_to", [MOVE], [("step", "s_added_later")])
    tape = Tape(shop())
    tape.enter("ask")
    tape.take(tape.nodes["ask"].edges[0], ["day"])
    assert tape.judge(r).status == "not_checkable"


def test_never_after():
    tape = Tape(shop())
    tape.enter("ask")
    r = SHOP_RULES["never after"]
    assert tape.judge(r).status == "not_triggered"
    tape.take(tape.nodes["ask"].edges[0], ["day"])
    tape.tool("book_appointment", True)  # before it is fine
    tape.tool("cancel_appointment", True)
    assert tape.judge(r).status == "kept" and check_trace(r, tape.events, tape.config, None).status == "pending"
    tape.tool("book_appointment", False)  # failing changes nothing in the records
    assert tape.judge(r).status == "kept"
    tape.tool("book_appointment", True)
    found = tape.judge(r)
    assert found.status == "violated" and found.seq == tape.events[-1]["seq"]
    assert found.reason == "An appointment being booked came after an appointment being cancelled."


def test_only_the_last_trigger_counts():
    tape = Tape(shop())
    tape.enter("ask")
    move, back = tape.nodes["ask"].edges[0], tape.nodes["pick"].edges[1]
    tape.take(move, ["day"])
    tape.tool("cancel_appointment", True)
    assert tape.judge(SHOP_RULES["leads, any"]).status == "kept"
    tape.take(back, [])
    tape.take(move, ["day"])
    assert tape.judge(SHOP_RULES["leads, any"]).status == "violated"


# ---- in the document -----------------------------------------------------------------------


def test_ids_diff_and_old_documents():
    old = AgentConfig.from_dict(minimal())
    assert old.rules == [] and old.guidelines == []
    doc = old.to_dict()
    check = {"type": "max_retries", "text": "Two.", "a": [atom("tool_called", "lookup_patient")], "max": 1}
    doc["guidelines"] = [{"text": "One.", "checks": [check]}]
    new = AgentConfig.from_dict(doc)
    assert new.guidelines[0].id.startswith("gl_") and new.rules[0].id.startswith("rule_")
    assert AgentConfig.from_dict(doc).to_dict() == new.to_dict()  # the same ids every time
    d = diff(old, new)
    assert d["rules"]["added"] == [{"id": new.rules[0].id, "text": "Two."}] and not d["empty"]
    changed = new.model_copy(deep=True)
    changed.rules[0].max = 3
    d = diff(new, changed)
    assert [r["id"] for r in d["rules"]["changed"]] == [new.rules[0].id]
    assert d["guidelines"]["changed"] == []  # the line itself is the same


def test_the_seeded_agents_have_no_rule_problems():
    for path in BASELINES.glob("*.json"):
        assert rule_codes(AgentConfig.from_dict(load(path))) == [], path.stem


@pytest.fixture
def production_calls(tmp_db, monkeypatch):
    """The clinic scheduler with the tests' own stored calls."""
    from app.db import init_db, session_scope
    from app.seed import seed_baselines

    init_db()
    with session_scope() as s:
        seed_baselines(s)
    import_calls(monkeypatch)
    with session_scope() as s:
        yield s


def test_over_the_stored_calls(production_calls):
    """Checked by hand against the calls."""
    from app.rule_checks import guideline_lines, over_calls

    lines = guideline_lines(production_calls, "clinic_scheduler")
    found = {c["rule"]["id"]: c for line in lines for c in line["checks"]}
    assert {k: (v["graph"]["status"], v["calls"] and v["calls"]["violated"]) for k, v in found.items()} == {
        "rule_verify": ("enforced", 0),
        "rule_retries": ("not_enforced", 4),
        "rule_booked": ("not_enforced", 3),
        "rule_cancelled": ("not_enforced", 0),
        "rule_finish": ("enforced", None),
    }
    moved = rule("leads_to", [("transition", "tr_e1bc064b")], [CANCELLED], when=[BOOKED])
    row = over_calls(production_calls, "clinic_scheduler", [moved])["r"]
    assert (row["checked"], row["triggered"], row["kept"], row["violated"]) == (79, 22, 16, 6)
    assert [v["call_id"][-3:] for v in row["violations"]] == ["018", "099", "126", "138", "156", "177"]
    assert row["outside"] is None and row["versions"] == [1] and row["all_calls"] == 79

    line = next(x for x in lines if x["id"] == "gl_booked")
    assert line["status"] == "not_enforced" and len(line["broken_calls"]) == 3
    assert (
        line["checks"][0]["summary"]
        == "Some paths through the agent break it. 3 of the 48 calls it applies to broke it."
    )
    assert next(x for x in lines if x["id"] == "gl_advice") == {
        "id": "gl_advice",
        "text": "Never give medical advice.",
        "status": None,
        "broken_calls": [],
        "checks": [],
        "produced": {"step_ids": [], "transition_ids": [], "persona": True},
        "covered": True,
        "summary": "Can't be checked yet.",
    }


def test_one_line_reports_both_kinds_of_ending(production_calls):
    """The graph can only promise something about calls that reach the confirmation. The same thing left undone in
    the others is still counted, and said."""
    from app.rule_checks import results
    from app.store import config_at

    config = AgentConfig.from_dict(config_at(production_calls, "clinic_scheduler", "draft"))
    moved = rule(
        "leads_to",
        [("transition", "tr_e1bc064b")],
        [CANCELLED],
        when=[BOOKED],
        endings="good",
        good_endings=["step_d0c4047c"],
    )
    found = results(production_calls, "clinic_scheduler", config, [moved])[0]
    calls = found["calls"]
    assert (calls["triggered"], calls["violated"]) == (18, 3)
    assert (calls["outside"]["triggered"], calls["outside"]["violated"]) == (4, 3)
    assert [v["call_id"][-3:] for v in calls["outside"]["violations"]] == ["018", "126", "156"]
    assert found["summary"] == (
        "Some paths through the agent break it, for calls that end in confirm. "
        "3 of the 18 such calls broke it, and 3 of 4 that ended another way."
    )


def test_calls_are_counted_on_the_versions_that_broke_a_rule(production_calls):
    """As a finding does it: the good calls of another version don't make a problem look smaller."""
    from app import store
    from app.models import Call
    from app.rule_checks import guideline_lines

    s = production_calls
    draft = store.config_at(s, "clinic_scheduler", "draft")
    store.save_draft(s, "clinic_scheduler", {**draft, "persona": "Somebody else."})
    store.create_version(s, "clinic_scheduler")
    for number in ("036", "038", "051", "099"):  # the three that broke it, and one that kept it
        s.get(Call, f"clinic_scheduler-{number}").version_number = 2
    s.flush()
    lines = {x["id"]: x["checks"][0] for x in guideline_lines(s, "clinic_scheduler") if x["checks"]}
    booked = lines["gl_booked"]
    assert booked["summary"] == (
        "Some paths through the agent break it. 3 of the 4 calls on version 2 it applies to broke it."
    )
    calls = booked["calls"]
    assert (calls["checked"], calls["triggered"], calls["violated"]) == (4, 4, 3)
    assert (calls["versions"], calls["other_versions"]) == ([2], [1])
    kept = next(c["calls"] for c in lines.values() if c["rule"]["id"] == "rule_verify")
    assert (kept["checked"], kept["versions"], kept["other_versions"]) == (79, [1, 2], [])


@pytest.mark.parametrize(
    "r, at, other",
    [
        # What has to come first is done nowhere else than on the path itself: nothing more to point at.
        (rule("before", [BOOKED], [CANCELLED]), "pick", None),
        (rule("before", [("step", "s_done")], [CANCELLED]), "pick", ("done", "This has to come first")),
        (
            rule("before", [("transition", "tr_chosen")], [("step", "s_person")]),
            "person",
            ("pick", "This has to come first"),
        ),
        (rule("never_after", [MOVE], [CANCELLED]), "pick", ("ask", "After this")),
        (rule("never_after", [("field", "day")], [("step", "s_person")]), "person", ("ask", "After this")),
        (rule("max_retries", [("transition", "tr_back")], max=1), "ask", None),
        (rule("leads_to", [NEW], [BOOKED]), "done", ("pick", "This was left out")),
        (rule("leads_to", [("step", "s_ask")], [BOOKED]), "person", ("pick", "This was left out")),
        (rule("always_reachable", [("step", "s_person")]), "ask", ("person", "This can't be reached")),
    ],
)
def test_how_a_rule_breaks_is_shown_for_every_type(r, at, other):
    config = shop()
    found = how_it_breaks(r, config, check_graph(r, config))
    assert found["says"] and config.node_by_id(found["step_id"]).name == at
    got = found["other"] and (config.node_by_id(found["other"]["step_id"]).name, found["other"]["says"])
    assert got == other


def test_a_rule_that_holds_has_nothing_to_show():
    r = rule("before", [BOOKED], [CHOSEN])
    config = shop(requires=["book_appointment"])
    assert how_it_breaks(r, config, check_graph(r, config)) is None
