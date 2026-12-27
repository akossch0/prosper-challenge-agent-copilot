"""Structural agent diff keyed by ids. Pure functions, no I/O."""

import copy

from agent_builder import AgentConfig
from agent_builder.diff import diff
from tests.helpers import minimal


def base() -> dict:
    return AgentConfig.from_dict(minimal(global_edges=[{"function": "bail", "target": "b"}])).to_dict()


def test_identical_is_empty():
    d = diff(base(), base())
    assert d["empty"] is True and d["agent"] == {}
    assert all(not v for k in ("steps", "transitions", "globals", "inputs") for v in d[k].values())


def test_agent_fields():
    b = base()
    b["persona"] = "New persona."
    b["model"] = "other"
    b["meta"] = {"by": "copilot"}
    d = diff(base(), b)
    assert set(d["agent"]) == {"persona", "model", "meta"} and d["agent"]["model"]["to"] == "other"
    assert d["empty"] is False


def test_steps_added_removed_changed():
    b = base()
    removed = b["nodes"].pop(1)
    b["nodes"].append({"name": "c", "end": True})
    b["nodes"][0]["task_messages"][0]["content"] = "Say hello."
    b["nodes"][0]["tools"] = ["lookup_patient"]
    d = diff(base(), b)
    assert d["steps"]["removed"] == [{"id": removed["id"], "name": "b"}]
    assert [s["name"] for s in d["steps"]["added"]] == ["c"]
    assert d["steps"]["changed"] == [{"id": b["nodes"][0]["id"], "name": "a", "fields": ["task_messages", "tools"]}]


def test_rename_keeps_identity():
    a = base()
    b = copy.deepcopy(a)
    b["nodes"][1]["name"] = "goodbye"
    b["nodes"][0]["edges"][0]["target"] = "goodbye"
    b["global_edges"][0]["target"] = "goodbye"
    d = diff(a, b)
    assert d["steps"]["renamed"] == [{"id": a["nodes"][1]["id"], "from": "b", "to": "goodbye"}]
    assert d["steps"]["added"] == [] and d["steps"]["removed"] == [] and d["steps"]["changed"] == []
    # Following a rename is not a retarget.
    assert d["transitions"]["changed"] == [] and d["globals"]["changed"] == []


def test_renaming_the_start_step_is_not_a_new_start():
    a = base()
    b = copy.deepcopy(a)
    b["nodes"][0]["name"] = "hello"
    b["initial_node"] = "hello"
    assert "initial_node" not in diff(a, b)["agent"]


def test_transitions_added_removed_changed_retargeted():
    a = base()
    a["nodes"].append({"id": "step_c", "name": "c", "end": True})
    b = copy.deepcopy(a)
    edge_id = b["nodes"][0]["edges"][0]["id"]
    b["nodes"][0]["edges"][0]["target"] = "c"
    b["nodes"][0]["edges"][0]["description"] = "Go to c."
    b["nodes"][0]["edges"].append({"function": "skip", "target": "c"})
    d = diff(a, b)
    ch = d["transitions"]["changed"]
    assert len(ch) == 1 and ch[0]["id"] == edge_id and ch[0]["step"] == "a"
    assert ch[0]["fields"] == ["description", "target"] and ch[0]["retargeted"] == {"from": "b", "to": "c"}
    assert ch[0]["moved"] is None
    added = d["transitions"]["added"]
    assert len(added) == 1 and added[0]["function"] == "skip" and added[0]["step"] == "a"
    d2 = diff(b, a)
    assert [t["function"] for t in d2["transitions"]["removed"]] == ["skip"]


def test_transition_moved_between_steps():
    a = base()
    b = copy.deepcopy(a)
    edge = b["nodes"][0]["edges"].pop(0)
    b["nodes"][1]["edges"].append(edge)
    ch = diff(a, b)["transitions"]["changed"]
    assert ch[0]["moved"] == {"from": "a", "to": "b"} and "step" in ch[0]["fields"]


def test_globals():
    a = base()
    b = copy.deepcopy(a)
    b["global_edges"][0]["required"] = []
    b["global_edges"][0]["properties"] = {"why": {"type": "string"}}
    b["global_edges"].append({"function": "transfer", "target": "a"})
    d = diff(a, b)
    assert d["globals"]["changed"][0]["fields"] == ["properties"]
    assert d["globals"]["changed"][0]["retargeted"] is None
    assert [g["function"] for g in d["globals"]["added"]] == ["transfer"]
    assert "step" not in d["globals"]["added"][0]
    assert d["transitions"]["added"] == []


def test_inputs():
    a = base()
    a["inputs"] = [{"name": "x", "label": "X"}, {"name": "y"}]
    b = copy.deepcopy(a)
    b["inputs"] = [{"name": "x", "label": "Ex"}, {"name": "z"}]
    assert diff(a, b)["inputs"] == {"added": ["z"], "removed": ["y"], "changed": ["x"]}


def test_id_less_inputs_diff_by_derived_ids():
    # Two id-less documents of the same agent get the same ids, so they diff as equal.
    assert diff(minimal(), minimal())["empty"] is True


def test_renaming_a_step_does_not_move_its_transitions():
    b = base()
    b["nodes"][0]["name"] = "welcome"
    b["initial_node"] = "welcome"
    d = diff(base(), b)
    assert d["steps"]["renamed"] and d["transitions"]["changed"] == []


def test_bool_to_number_is_a_change():
    a = base()
    a["meta"] = {"q": True}
    b = copy.deepcopy(a)
    b["meta"] = {"q": 1}
    assert diff(a, b)["agent"] == {"meta": {"from": {"q": True}, "to": {"q": 1}}}


def test_swapping_step_names_reports_the_changed_start():
    """initial_node keeps its text but now names the other step: the start changed."""
    b = base()
    b["nodes"][0]["name"], b["nodes"][1]["name"] = "b", "a"
    for n in b["nodes"]:
        n["edges"] = []
    b["global_edges"] = []
    a = base()
    a["global_edges"] = []
    for n in a["nodes"]:
        n["edges"] = []
    d = diff(a, b)
    assert d["agent"]["initial_node"] == {"from": "a", "to": "a"}
    assert len(d["steps"]["renamed"]) == 2 and d["empty"] is False


def test_a_copied_step_that_kept_its_id_is_added():
    b = base()
    copy_ = copy.deepcopy(b["nodes"][0])
    copy_["name"] = "a_copy"
    b["nodes"].append(copy_)
    d = diff(base(), b)
    assert d["empty"] is False
    assert d["steps"]["added"] == [{"id": f"{copy_['id']}#2", "name": "a_copy"}]
    assert [t["id"] for t in d["transitions"]["added"]] == [f"{copy_['edges'][0]['id']}#2"]


def test_patch_copy_of_a_step_is_not_an_empty_diff():
    from agent_builder.patch import patch_agent

    result = patch_agent(base(), [{"op": "copy", "from": "/nodes/0", "path": "/nodes/-"}])
    assert result.diff["empty"] is False
