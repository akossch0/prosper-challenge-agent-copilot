#
# RFC 6902 JSON Patch over an agent document.
#
#   new_doc = apply_patch(doc, ops)              # pure: `doc` is never mutated
#   result  = patch_agent(config, ops)           # parse + validate + diff, no I/O
#
# Ops: add, remove, replace, move, copy, test, with RFC 6901 pointers ("/nodes/0/name",
# "-" appends to a list, "~1" is "/", "~0" is "~"). Any bad op raises PatchError with
# the op's index, and nothing is applied (all or nothing). The UI and the copilot share
# this gate: the API's draft patch endpoint is a thin wrapper around `patch_agent`.
#

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any, Optional, Union

from .schema import AgentConfig
from .validation import Problem, validate

OPS = ("add", "remove", "replace", "move", "copy", "test")
_MISSING = object()


class PatchError(ValueError):
    """An op is malformed, points nowhere, or a `test` op failed."""

    def __init__(self, message: str, *, index: Optional[int] = None, kind: str = "invalid_patch"):
        self.index = index
        self.kind = kind  # invalid_patch | test_failed
        self.message = message
        super().__init__(f"op {index}: {message}" if index is not None else message)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "index": self.index, "message": self.message}


# ---- pointers -----------------------------------------------------------------------


def parse_pointer(pointer: Any) -> list[str]:
    if not isinstance(pointer, str):
        raise PatchError("a path must be a string")
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise PatchError(f"path '{pointer}' must start with '/'")
    tokens = pointer[1:].split("/")
    for t in tokens:
        # RFC 6901: '~' is only valid as '~0' or '~1'.
        if re.search(r"~(?![01])", t):
            raise PatchError(f"path '{pointer[:80]}' has an invalid escape: use ~0 for '~' and ~1 for '/'")
    return [t.replace("~1", "/").replace("~0", "~") for t in tokens]


def _index(container: list, token: str, *, for_add: bool) -> int:
    if for_add and token == "-":
        return len(container)
    # ASCII digits only: "²".isdigit() is True but int("²") raises.
    if not (token.isascii() and token.isdigit()) or (len(token) > 1 and token[0] == "0"):
        raise PatchError(f"'{token[:12]}' is not a list index")
    # No list is that long; int() of a huge digit string raises (or is slow).
    if len(token) > 9:
        raise PatchError(f"index {token[:12]}... is out of range (list has {len(container)} items)")
    i = int(token)
    limit = len(container) if for_add else len(container) - 1
    if i > limit:
        raise PatchError(f"index {i} is out of range (list has {len(container)} items)")
    return i


def _parent(doc: Any, tokens: list[str]) -> Any:
    node = doc
    for token in tokens[:-1]:
        node = _child(node, token)
    return node


def _child(node: Any, token: str) -> Any:
    if isinstance(node, dict):
        if token not in node:
            raise PatchError(f"'{token}' does not exist")
        return node[token]
    if isinstance(node, list):
        return node[_index(node, token, for_add=False)]
    raise PatchError(f"cannot step into a {type(node).__name__} with '{token}'")


def _get(doc: Any, tokens: list[str]) -> Any:
    node = doc
    for token in tokens:
        node = _child(node, token)
    return node


def _add(doc: Any, tokens: list[str], value: Any) -> Any:
    if not tokens:
        return value
    parent, last = _parent(doc, tokens), tokens[-1]
    if isinstance(parent, dict):
        parent[last] = value
    elif isinstance(parent, list):
        parent.insert(_index(parent, last, for_add=True), value)
    else:
        raise PatchError(f"cannot add into a {type(parent).__name__}")
    return doc


def _remove(doc: Any, tokens: list[str]) -> tuple[Any, Any]:
    if not tokens:
        raise PatchError("cannot remove the whole document")
    parent, last = _parent(doc, tokens), tokens[-1]
    if isinstance(parent, dict):
        if last not in parent:
            raise PatchError(f"'{last}' does not exist")
        return doc, parent.pop(last)
    if isinstance(parent, list):
        return doc, parent.pop(_index(parent, last, for_add=False))
    raise PatchError(f"cannot remove from a {type(parent).__name__}")


def _json_equal(a: Any, b: Any) -> bool:
    """JSON equality: bool is not a number, 1 == 1.0, dict order does not matter."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


# ---- apply --------------------------------------------------------------------------


def _apply_one(doc: Any, op: Any) -> Any:
    if not isinstance(op, dict):
        raise PatchError("an op must be an object")
    name = op.get("op")
    if name not in OPS:
        raise PatchError(f"unknown op '{name}', expected one of {', '.join(OPS)}")
    tokens = parse_pointer(op.get("path"))
    value = op.get("value", _MISSING)
    if name in ("add", "replace", "test") and value is _MISSING:
        raise PatchError(f"'{name}' needs a value")

    if name == "add":
        return _add(doc, tokens, copy.deepcopy(value))
    if name == "remove":
        return _remove(doc, tokens)[0]
    if name == "replace":
        _get(doc, tokens)  # must exist
        if not tokens:
            return copy.deepcopy(value)
        doc, _ = _remove(doc, tokens)
        return _add(doc, tokens, copy.deepcopy(value))
    if name == "test":
        if not _json_equal(_get(doc, tokens), value):
            raise PatchError(f"test failed at '{op['path']}'", kind="test_failed")
        return doc
    # move / copy
    if "from" not in op:
        raise PatchError(f"'{name}' needs a from")
    src = parse_pointer(op["from"])
    if name == "move":
        if tokens[: len(src)] == src and len(tokens) > len(src):
            raise PatchError("cannot move a value into its own child")
        if tokens == src:
            _get(doc, src)
            return doc
        doc, moved = _remove(doc, src)
        return _add(doc, tokens, moved)
    return _add(doc, tokens, copy.deepcopy(_get(doc, src)))


def apply_patch(doc: Any, ops: list) -> Any:
    """Apply RFC 6902 ops to a deep copy of `doc` and return it. All or nothing."""
    if not isinstance(ops, list):
        raise PatchError("ops must be a list")
    out = copy.deepcopy(doc)
    for i, op in enumerate(ops):
        try:
            out = _apply_one(out, op)
        except PatchError as e:
            raise PatchError(e.message, index=i, kind=e.kind) from None
    return out


# ---- agent-level helper -------------------------------------------------------------


@dataclass
class PatchResult:
    config: AgentConfig  # the patched agent, ids normalized
    problems: list[Problem]
    diff: dict  # diff(before, after), see diff.py


def patch_agent(config: Union[AgentConfig, dict], ops: list) -> PatchResult:
    """Apply ops to an agent: patch, shape check (pydantic.ValidationError), validate, diff.

    Raises PatchError for a bad op and pydantic.ValidationError when the result is not an
    agent. Pure: nothing is saved.
    """
    from .diff import diff

    before = config if isinstance(config, AgentConfig) else AgentConfig.from_dict(config)
    after = AgentConfig.from_dict(apply_patch(before.to_dict(), ops))
    return PatchResult(config=after, problems=validate(after), diff=diff(before, after))
