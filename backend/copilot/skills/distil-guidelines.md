---
name: distil-guidelines
description: Turning a clinic's raw notes, emails or transcripts into a short list of guideline lines.
---
# Distil guidelines from raw notes

1. Read every note with `read_notes`.
2. Write one line per thing the clinic wants. Plain words, one idea each, as an instruction the clinic would recognise. Ten to twenty lines cover most clinics.
3. Keep their numbers, names and exact phrases. Never add something they did not say, however sensible.
4. Leave out greetings, prices, opinions about vendors, private remarks and anything they put off to later. Say in your message what you left out if they might miss it.
5. **Where two notes disagree, or something is left undecided, ask.** Look for it on purpose: the same subject in two notes, "let's see", "no decision", a question nobody answered. One question per message, the most important first. Don't pick one side silently, and don't hold up the rest of the work for it.
6. The agent has no steps yet: the lines go into the first draft (load `build-from-guidelines`). It has steps: `propose` the lines that change, with `set_guideline` for one that is only reworded, and say which note each comes from.
