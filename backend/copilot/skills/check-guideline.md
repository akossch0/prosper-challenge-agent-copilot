---
name: check-guideline
description: The engineer wants to know whether calls keep one guideline, also when it is about words, tone or how the caller felt.
---
# Check a guideline by reading

Code already checks what it can: steps, tools and collected details, in every call. You are here for the rest: what was said, how it was said, and how the caller took it. Your answer is a judgement on the calls you read, not a proof.

1. **Say what would break it.** Turn the line into one or two things you could point at in a transcript. If the line can mean two different things, ask one short question and stop.
2. **Pick six to eight calls** of the newest version where it could go wrong, with `search_calls`: calls that reached the step it is about, or where certain words were said. For tone and mood, start with calls that hung up or were passed on, then take a few that ended well. Don't pick only bad ones.
3. **Have them read** with `ask_subagents`, one call each: write what would break the line into the task, ask for kept, broken or doesn't come up, and count the broken ones. Broken needs a line that can be quoted. Then read the broken ones yourself with `read_call`. If you hesitate, it isn't broken; say it was close.
4. **Look at the agent** when you found a break: does a step's text ask for it, forbid it, or say nothing about it?
5. **Then**
   - Broken because of the agent: propose the smallest change, usually to the wording of one step. Load `fix-from-calls` only if the graph itself has to change.
   - No check yet, but one of the types in `write-rules` fits: propose that check, so code does it in every call from now on. With a fix as well, both go into one proposal.
   - Neither: propose nothing.

**Your answer:** first whether it was broken, in how many of the calls you read and how many there are ("Broken in 2 of the 8 calls I read, out of 55 on version 3"). Then the clearest example, quoted, with its call number. Never speak about the calls you didn't read.

**No stored calls:** read the steps it concerns, and say what their text already makes sure of and what it leaves open.
