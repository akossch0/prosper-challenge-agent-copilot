#
# Rules drafted apart from the graph, so the two can check each other.
#
# When one pass writes both the graph and the rules about it, they agree because they share the same
# misreading. So a second call to the model gets the guideline lines and nothing else: not the graph,
# not the chat. It says what must hold in words and tool results. The copilot then ties each idea to
# the steps it built (`check_rule`). Where the graph breaks an idea, one of the two readings is wrong,
# and code found it.
#

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

from agent_builder.schema import AgentConfig
from mocks.tools import TOOLS

INSTRUCTIONS = """\
You read what a clinic wants from its phone agent and write down what must always hold in a call, as rules a program \
can check. You have not seen the agent. Don't guess how it is built.

A rule has one of these types
- before: b never happens until a has.
- never_after: once a has happened, b never happens in the rest of the call.
- leads_to: once a has happened, b has to happen before the call ends.
- max_retries: a happens at most `max` times in a call.
- always_reachable: wherever the caller is in the call, there is a way to a.

`a` and `b` are things that happen in a call. Where a tool result says it, use the tool: "lookup_patient succeeded", \
"book_appointment failed". Otherwise a few plain words: "the agent asks for the reason", "the call goes to the front \
desk".

Only write a rule for a line that needs one: an order that matters, something that must follow, a limit. At most one or \
two per line, and none for tone, wording or facts. Say for each why breaking it would hurt somebody. Between four and \
eight rules cover most clinics. If a line can be read in two ways that lead to different rules, don't write one: put the \
line under `unclear` with the two readings."""


class RuleIdea(BaseModel):
    guideline_id: str
    text: str = Field(description="The rule in plain words, as the clinic would say it. No steps, tools or records.")
    type: Literal["before", "never_after", "leads_to", "max_retries", "always_reachable"]
    a: list[str]
    b: list[str] = []
    max: Optional[int] = None
    why: str = Field(description="Who is hurt when it is broken, in a few words.")


class Unclear(BaseModel):
    guideline_id: str
    readings: list[str]


class RuleIdeas(BaseModel):
    rules: list[RuleIdea]
    unclear: list[Unclear] = []


def prompt(config: AgentConfig) -> str:
    """Everything the second reader gets."""
    lines = "\n".join(f"[{g.id}] {g.text}" for g in config.guidelines)
    tools = "\n".join(f"- {t.name}: succeeds when {t.success}" for t in TOOLS.values())
    kind = "People call the clinic." if config.direction == "incoming" else "The agent calls somebody about one record."
    return f"{kind}\n\nWhat the clinic wants:\n{lines}\n\nTools the agent can have:\n{tools}"
