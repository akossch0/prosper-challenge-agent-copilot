#
# The Agent Copilot: chats that read an agent and its calls, and propose changes a person applies.
#
#   ops.py        typed edits, compiled to JSON Patch
#   proposals.py  a change to one draft revision: made, grown, checked, applied or discarded
#   checks.py     lint and the graph check of a change, free and always current
#   gate.py       the test calls of a change, when somebody asks for them
#   judging.py    whether a test call went well: checks in code, then two readers
#   check_rows.py the Checks section of the card, one sentence per result
#   stream.py     the event stream the UI follows
#   runtime.py    what an agent harness must do for us; pydantic_runtime.py does it with Pydantic AI
#   tools.py      what the copilot can do. Applying is not among them.
#   subagents.py  the ones the copilot has read for it, up to 8 at once
#   texts.py      a call and an agent as text, for whoever reads them
#   context.py    the fresh summary of the agent each turn starts with
#   skills/       playbooks it loads when needed
#   rule_ideas.py the second reader, who drafts rules without seeing the graph
#   broken.py     which stored calls broke a guideline, by code; findings.py keeps it
#   numbers.py    counts over the stored calls, for the copilot when it looks into something
#   callers.py    the saved callers, and having them call the draft
#   chats.py      chats and their turns, which outlive the browser tab
#
