---
name: fix-from-calls
description: A call, or a pattern across calls, went wrong and the agent should change so it can't happen again.
---
# Fix a problem seen in calls

1. **See it.** `read_numbers` shows where calls hang up, come back or get stuck. Read the call you were given, or search for calls that match the complaint and read two or three. Compare what the agent *said* with what its tools *did*. Then read one similar call that went well: the fix must not break it.
2. **Name the cause** in one sentence about the graph: which step, which transition, and what nothing checks. "The model forgot" is not a cause. What let it forget is.
3. **Say what should always hold.** Find the guideline line it comes from. If no rule checks that line yet, write one (load `write-rules`) and run it over the stored calls. The count tells you how big the problem is, and whether you missed calls or caught good ones.
4. **Pick the smallest change that makes it impossible, not just unlikely.** From weakest to strongest:
   - wording: a step's instructions, or when a transition is taken. The model can still ignore it.
   - fields: what a transition must collect.
   - `requires`: the runtime refuses the transition until a tool has succeeded.
   - structure: another step or route.

   If a tool result decides whether a step is done, use `requires`. It holds for everyone who takes that transition, so if only some callers need the tool, those callers need a transition of their own that no one else shares, and must not be able to take the other one. Often that means a route of their own from the point where the calls split.
5. **Check before you propose.** Use `try_change` until the rule is enforced or you can say exactly which path is left and why. Read the breaking path it returns: it shows what you missed. Look at the warnings too, such as steps nothing leads to.
6. **Try it once or twice.** You have three simulated calls. Use them on your change with a caller like the one in the call; what the draft does is in the stored calls. Give them every fact they could be asked for, their own name included if they call for someone else. A step that waits for a tool needs instructions that say what to do if the tool fails, and a way out.
7. **Propose** the change with `propose`, and the new rule, if there is one, in the same proposal. Write down the caller this is about with `save_caller` and name it in `target_callers`, with a saved one that takes the same way. Give the calls as evidence, and `why` with the number of calls. If its checks fail you get the reasons: fix those and propose again. What you can't fix, name in your message.
