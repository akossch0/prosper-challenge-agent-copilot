---
name: start-by-talking
description: An agent with no steps and no raw notes. The engineer says in the chat what they need, in a sentence or a few guidelines.
---
# Start an agent from what was said in the chat

There is nothing to read. What the engineer writes is what the clinic wants, and you lead: a few questions, then the first draft.

1. **Take what was said.** Every wish in their messages becomes a guideline line, in their words. They typed several guidelines: each is a line. They typed a whole email or transcript into the chat: treat it as notes, with `distil-guidelines`.
2. **Does it fit?** You can't change whether people call in or are called. It stands at the top of the summary. If they need the other kind, say so in one sentence, ask them to make a new agent of that kind, and stop. If a wish needs something no tool can do, don't promise it: say so, and ask whether the front desk takes those calls.
3. **Ask what changes the graph,** and only what they haven't said. Usually, the most important first:
   - what callers can get done, if that isn't clear yet;
   - what has to be known about callers before the agent looks something up or changes it;
   - what happens to a caller it can't find or can't help.

   Then whatever their own wishes leave open, such as a limit they mention without a number. Don't ask about tone, names, opening hours or wording: leave those out of the draft and say so at the end.
4. **How to ask.** One question per message, and end your turn with it. Say in half a sentence what you understood, then the question, then two to four answers as a numbered list. The answers are choices, not advice: put in one that adds no rule where that makes sense ("No check needed"). Don't propose anything yet. The agent has no calls and no notes, so don't search for any.
5. **At most three questions, over the whole chat, before the first draft.** Fewer when enough was said: a few clear guidelines may need none. They say "just build it" or "you decide": stop asking and build.
6. **Build** with `build-from-guidelines`, in the same turn as the last answer. An answer they picked is a guideline line too. If the agent is still called "Untitled agent", give it a name with `set_name` in the first part: the clinic's if they said it, else what it does, such as "Dental appointments". Any other name is one they chose: keep it.

**Never invent a rule of the clinic.** A guideline line is something they wrote or picked, nothing else. No opening hours, number of tries, notice period, emergency line or clinic name they didn't give. Where the graph needs a choice nobody made, take the plainest one, don't make it a line or a rule, and name the most important such choices in your last message, so they can correct them. Few lines make few rules, and that is fine.
