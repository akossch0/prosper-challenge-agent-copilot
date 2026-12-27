"""Replay a recorded copilot turn: the model's answers come from the recording, everything else runs for real.

    runtime = replay_runtime(json.loads(path.read_text()))     # recording.json, written by `python -m copilot ask`

New things (proposals, callers, steps, simulated calls) get other ids than when it was recorded, and the model's later
tool calls name them. So the ids in each recorded tool result are matched, in order, with those in the
live one, and swapped in what follows.
"""

import re

from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from copilot.pydantic_runtime import PydanticRuntime
from copilot.runtime import Usage

ID = re.compile(r"\b(?:(?:p_|sd_|step_|tr_|rule_|gl_)[0-9a-f]{8,12}|[0-9a-f]{12})\b")


def replay_runtime(history: list[dict], *, turn: int = 1) -> PydanticRuntime:
    """`turn`: which of the user's messages in the recording is being answered, the first one or a later one."""
    starts = [i for i, m in enumerate(history) if any(p["part_kind"] == "user-prompt" for p in m["parts"])]
    answers = [m for m in history[starts[turn - 1] :] if m["kind"] == "response"]
    recorded = {p["tool_call_id"]: p["content"] for m in history for p in m["parts"] if p["part_kind"] == "tool-return"}
    left = iter(answers)

    async def stream(messages, info):
        new_ids: dict[str, str] = {}
        for part in (p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)):
            old, new = ID.findall(recorded.get(part.tool_call_id, "")), ID.findall(str(part.content))
            if len(old) == len(new):
                new_ids.update(zip(old, new))
        calls = 0
        for part in next(left)["parts"]:
            if part["part_kind"] == "text":
                yield part["content"]
            elif part["part_kind"] == "tool-call":
                args = ID.sub(lambda m: new_ids.get(m[0], m[0]), part["args"])
                yield {calls: DeltaToolCall(part["tool_name"], args, tool_call_id=part["tool_call_id"])}
                calls += 1

    runtime = PydanticRuntime(lambda _name: FunctionModel(stream_function=stream))
    names = {p["tool_call_id"]: p["tool_name"] for m in answers for p in m["parts"] if p["part_kind"] == "tool-call"}
    apart = iter([recorded[i] for i, name in names.items() if name == "draft_rules_apart" and i in recorded])

    async def answer(_model, _instructions, _prompt, shape):  # what the second reader said when it was recorded
        return shape.model_validate_json(next(apart)), Usage()

    runtime.answer = answer
    return runtime
