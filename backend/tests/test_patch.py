"""RFC 6902 patch over an agent document. Pure functions, no I/O."""

import pytest
from pydantic import ValidationError

from agent_builder import AgentConfig
from agent_builder.patch import PatchError, apply_patch, patch_agent
from tests.helpers import minimal

DOC = {"a": {"b": [1, 2, 3]}, "s": "x", "slash/key": 1, "tilde~key": 2}


def test_add():
    assert apply_patch(DOC, [{"op": "add", "path": "/a/c", "value": 9}])["a"]["c"] == 9
    assert apply_patch(DOC, [{"op": "add", "path": "/a/b/1", "value": 9}])["a"]["b"] == [1, 9, 2, 3]
    assert apply_patch(DOC, [{"op": "add", "path": "/a/b/-", "value": 9}])["a"]["b"] == [1, 2, 3, 9]
    assert apply_patch(DOC, [{"op": "add", "path": "/a/b/3", "value": 9}])["a"]["b"] == [1, 2, 3, 9]
    assert apply_patch(DOC, [{"op": "add", "path": "", "value": {"z": 1}}]) == {"z": 1}


def test_remove():
    assert "s" not in apply_patch(DOC, [{"op": "remove", "path": "/s"}])
    assert apply_patch(DOC, [{"op": "remove", "path": "/a/b/0"}])["a"]["b"] == [2, 3]


def test_replace():
    assert apply_patch(DOC, [{"op": "replace", "path": "/s", "value": None}])["s"] is None
    assert apply_patch(DOC, [{"op": "replace", "path": "/a/b/2", "value": 7}])["a"]["b"] == [1, 2, 7]


def test_move():
    out = apply_patch(DOC, [{"op": "move", "from": "/s", "path": "/a/s"}])
    assert "s" not in out and out["a"]["s"] == "x"
    assert apply_patch(DOC, [{"op": "move", "from": "/a/b/0", "path": "/a/b/-"}])["a"]["b"] == [2, 3, 1]


def test_copy_is_deep():
    out = apply_patch(DOC, [{"op": "copy", "from": "/a/b", "path": "/c"}, {"op": "add", "path": "/c/-", "value": 4}])
    assert out["c"] == [1, 2, 3, 4] and out["a"]["b"] == [1, 2, 3]


def test_test_op():
    assert apply_patch(DOC, [{"op": "test", "path": "/a/b", "value": [1, 2, 3.0]}]) == DOC
    with pytest.raises(PatchError) as e:
        apply_patch(DOC, [{"op": "test", "path": "/a/b/0", "value": True}])  # bool is not 1
    assert e.value.kind == "test_failed" and e.value.index == 0


def test_pointer_escapes():
    out = apply_patch(
        DOC, [{"op": "replace", "path": "/slash~1key", "value": 5}, {"op": "remove", "path": "/tilde~0key"}]
    )
    assert out["slash/key"] == 5 and "tilde~key" not in out


def test_input_is_never_mutated_and_all_or_nothing():
    before = {"a": {"b": [1, 2, 3]}}
    with pytest.raises(PatchError) as e:
        apply_patch(before, [{"op": "add", "path": "/a/b/-", "value": 4}, {"op": "remove", "path": "/nope"}])
    assert e.value.index == 1
    assert before == {"a": {"b": [1, 2, 3]}}


@pytest.mark.parametrize(
    "op",
    [
        {"op": "frobnicate", "path": "/s"},
        {"op": "add", "path": "/s"},  # no value
        {"op": "add", "value": 1},  # no path
        {"op": "add", "path": "s", "value": 1},  # no leading slash
        {"op": "remove", "path": "/missing"},
        {"op": "replace", "path": "/missing", "value": 1},
        {"op": "add", "path": "/a/b/9", "value": 1},  # out of range
        {"op": "add", "path": "/a/b/01", "value": 1},  # leading zero
        {"op": "remove", "path": "/a/b/-"},
        {"op": "move", "path": "/x"},  # no from
        {"op": "move", "from": "/a", "path": "/a/inner"},  # into its own child
        {"op": "add", "path": "/s/deeper", "value": 1},  # into a string
        {"op": "remove", "path": ""},
        "not an object",
    ],
)
def test_invalid_ops(op):
    with pytest.raises(PatchError) as e:
        apply_patch(DOC, [op])
    assert e.value.kind == "invalid_patch" and e.value.index == 0
    assert set(e.value.to_dict()) == {"kind", "index", "message"}


def test_ops_must_be_a_list():
    with pytest.raises(PatchError):
        apply_patch(DOC, {"op": "add"})


# ---- agent level --------------------------------------------------------------------------


def test_patch_agent_validates_and_diffs():
    before = AgentConfig.from_dict(minimal())
    res = patch_agent(before, [{"op": "replace", "path": "/nodes/0/edges/0/target", "value": "nowhere"}])
    assert [p.code for p in res.problems if p.severity == "error"] == ["unknown_target"]
    assert res.diff["transitions"]["changed"][0]["retargeted"] == {"from": "b", "to": "nowhere"}
    assert before.nodes[0].edges[0].target == "b"  # pure


def test_patch_agent_new_step_gets_an_id():
    res = patch_agent(minimal(), [{"op": "add", "path": "/nodes/-", "value": {"name": "c", "end": True}}])
    assert res.config.node("c").id.startswith("step_")
    assert res.diff["steps"]["added"] == [{"id": res.config.node("c").id, "name": "c"}]


def test_patch_agent_shape_error():
    with pytest.raises(ValidationError):
        patch_agent(minimal(), [{"op": "replace", "path": "/nodes/0/end", "value": "not a bool"}])


@pytest.mark.parametrize("token", ["²", "١", "-1", "01", "x"])
def test_non_ascii_or_bad_index_is_a_patch_error(token):
    with pytest.raises(PatchError):
        apply_patch({"nodes": [1, 2]}, [{"op": "remove", "path": f"/nodes/{token}"}])


@pytest.mark.parametrize("token", ["9" * 4301, "1" * 10])
def test_huge_index_is_a_patch_error(token):
    with pytest.raises(PatchError):
        apply_patch({"nodes": [1, 2]}, [{"op": "remove", "path": f"/nodes/{token}"}])


@pytest.mark.parametrize("path", ["/meta/bad~2key", "/meta/trailing~", "/meta/~x"])
def test_invalid_pointer_escape_is_a_patch_error(path):
    with pytest.raises(PatchError):
        apply_patch({"meta": {}}, [{"op": "add", "path": path, "value": 1}])


def test_valid_pointer_escapes_still_work():
    out = apply_patch({"meta": {}}, [{"op": "add", "path": "/meta/a~1b~0c", "value": 1}])
    assert out == {"meta": {"a/b~c": 1}}
