---
name: build-from-guidelines
description: Building the first draft of an agent that has no steps yet, from notes or guideline lines.
---
# Build an agent from guidelines

Everything goes on one proposal with `propose`, in parts: `finished: false`, then `continue_proposal`. The engineer sees it grow.

1. **Lines.** There are raw notes: load `distil-guidelines` and read them. There are none: the lines come from the chat, after the questions in `start-by-talking`. First part: `set_name` if it is still called "Untitled agent" (any other name is the engineer's, keep it), the guideline lines with ids you choose (`gl_verify`), and the persona.
2. **Ask early.** If something in the notes is undecided and changes the graph (without notes you have asked already), build what does not depend on it, then end your turn with that one question and its answers. Go on when you have the answer.
3. **Main paths.** Second part: the steps and transitions for what most callers want. Then what goes wrong at each step: not found, nothing free, the caller changes their mind, asks for something else. Then the transitions that are available everywhere: a person, an emergency.
4. **Rules apart.** Call `draft_rules_apart`. That reader has not seen your graph. Tie each rule to your steps and tools, and check it with `check_rule` and `in_proposal`. The graph breaks one: find out which reading of the line is wrong. Usually the graph is missing a `requires` or lets two kinds of callers share a way out. A line it calls unclear: ask, or say how you read it. Add the rules that hold and matter, four to eight for ten lines or more, fewer for fewer lines.
5. **Every line.** Go through them. Each is a step, a transition, the persona or a rule, named in `from_lines`. Tell the engineer about any you could not cover.
6. **Callers.** Write down three to five with `save_caller` and `in_proposal`: the ordinary one for each main path, one who says everything at once, one who isn't found. Use patients that exist (below). You have three simulated calls: try the main paths, read what goes wrong, fix it.
7. **Finish** with `finished: true` and the callers in `target_callers`.

## How a good step graph looks

- **An engineer has to be able to read it.** A scheduling agent takes about 12 to 18 steps. A step is one stage of the call: what it asks together with the tool that uses the answer. Name and date of birth are one step with the lookup. Offering times, booking the chosen one and searching another day are one step too. Don't make a step for a tool alone, for a second question of the same kind, or for each way a tool can fail.
- Split a stage only when something has to be enforced between its halves (book the new one, then cancel the old one), or when callers need different ways out.
- End steps say the last sentence and nothing else. One per way a call can end, shared by everybody who ends that way.
- What a line forbids or requires has to be a step, a transition or a tool, not a sentence in a step's instructions: only those are enforced.
- **`requires`** on every transition that means "the tool worked". Not on one that records an answer when the tool runs before the question.
- If only some callers need a tool to have worked, they need their own way out. Moving an appointment is not booking plus a remark: give it its own steps, book first, then cancel the old one, then confirm.
- A lookup needs three ways out: found, not found and try again, not found for good. If the clinic set a number of tries and it matters, give the last try a step of its own, so the graph counts them.
- Instructions are for a voice: say what to ask and what to do with the answer, in two to five sentences. When a tool fails, say what to tell the caller and which way out to take.
- Handing a caller to the front desk is an end step that says they are being connected. The phone system does the rest, so it needs no tool.
- `guard` says when to take a transition, from the caller's side: "The caller has chosen one of the times."

## What belongs in the persona

Who the agent is and for whom, tone, what it never does. And always these, in your own words: replies are spoken, so plain sentences without lists or symbols, one or two short ones; ask one thing at a time; every turn says something and then stops for the answer; functions record what the other person already said, never call one in the same turn as the question it depends on, and never with details they have not given.

## Patients in the records, for callers

Dana Reyes, April 12, 1988, has an appointment. James Okafor, September 30, 1975, has one. Priya Natarajan, January 5, 1992, has one. Robert Kim, November 22, 1960, has none. Linda Alvarez, July 8, 1954, has one. Tom Becker, March 17, 2001, has one. For somebody who isn't found, make up a name.
