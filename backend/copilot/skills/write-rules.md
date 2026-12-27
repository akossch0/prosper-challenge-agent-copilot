---
name: write-rules
description: Turning a guideline line into a rule that code checks on the graph and over calls.
---
# Write a rule

A rule is one guideline line that code can check. Few rules, each worth approving. The clinic reads `text`, so write it as they would say it.

**Pick the type**
- `before`: b must never happen until a has. "Verify who they are before looking at appointments."
- `never_after`: once a has happened, b must not happen any more. "Once we know it is the wrong person, no appointment details." It is about the rest of the call; `before` is about what has to come first.
- `leads_to`: once a has happened, b has to follow before the call ends. "A moved appointment means the old one is cancelled." `when` narrows it to calls where something else happened too.
- `max_retries`: a at most `max` times.
- `always_reachable`: from every step there is a way to a, without the transitions available everywhere.

**Pick what it is about.** Prefer what happened over what was intended: a `side_effect` or `tool_ok` is a fact, a `transition` is what the model decided. Use the ids from the summary.

**Pick the endings** for `leads_to`. `any` also judges calls that ended early, by hang-up or transfer. It finds the most in stored calls. But a transition available everywhere can end a call at any moment, so the graph can rarely enforce it. `good`, with the end steps where the caller was told it worked, can usually be enforced. Check both. If they differ, give both numbers to the engineer and in `risk`: how many calls each finds, and what stays open.

**Check it** with `check_rule` before proposing:
- Calls it catches: open one or two. Really wrong?
- Calls you know are wrong that it misses: why?
- Good calls it catches: narrow it.
- `never_triggers`: it is about something that can't happen, so it proves nothing.

**Propose it** with `add_rule`, or `set_rule` for one that exists, together with the change that makes the agent keep it, if you make one. A rule alone may show that the agent can break it today: that is what it is for.

Tone, medical advice and anything about wording can't be a rule. Leave it a guideline and say so.
