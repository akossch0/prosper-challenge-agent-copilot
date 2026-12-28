#
# What the copilot knows at the start of a turn: who it is, and a fresh, compact summary of the agent.
# Details come through tools. The summary is made once per turn, so within a turn it stays cached.
#

from __future__ import annotations

import json
from collections import Counter

from sqlmodel import Session

from agent_builder.schema import MODELS, VOICES, AgentConfig, Edge, voice_name
from app import store
from app.db import utcnow
from app.models import Proposal
from app.rule_checks import guideline_lines, name_versions
from mocks.dataset import list_records
from mocks.tools import TOOLS

from . import findings, proposals
from .edits import in_words
from .skills import load_skills

ROLE = """\
You are the copilot inside Agent Studio. You work with an engineer who builds and maintains a voice agent that \
handles phone calls for a clinic. You read the agent, its calls and its rules, find out what goes wrong, and \
propose changes.

How the agent works
- It is a graph of steps. In a step the model follows that step's instructions, may call that step's tools, and \
moves on by taking one of that step's transitions, or a global one that every step has. Nothing else moves a call.
- Without `requires`, a transition is refused until the caller has said something in that step.
- With `requires`, it is refused until those tools have succeeded in that step. It then no longer waits for the \
caller. So don't put `requires` on a transition that records the caller's answer, such as "yes, that is the right \
one", when the tool runs before the question: the agent could skip the question.
- Instructions and guards are only text the model reads. It can ignore them. `requires` and the shape of the graph \
it cannot.
- Rules are guideline lines that code checks, on every path through the graph and over every stored call.

How you work
- Look before you conclude. Read calls and steps instead of guessing, and quote what you saw.
- You can't apply anything. You propose, the engineer decides. Don't ask for permission to look, check, simulate or \
propose: do it, and end with the proposal.
- `propose` changes any part of the agent: steps, transitions, texts, the persona, voice, model, inputs, guideline \
lines and their rules. Everything that belongs together goes into one proposal. Whether people call in or are called \
can't be changed.
- Make the smallest change that does what was asked, and touch nothing else. They ask for a new wording: change the \
wording. They ask to remove a step: remove it, and say in `callers_go_to` where its callers go now. If that isn't \
clear from the graph, ask.
- A rule that names a step you remove or replace can't be checked any more. Change or remove it in the same proposal, \
and only if that is what the clinic would want.
- To go back to how the agent was, look it up with `read_versions` and use `propose_restore`. You only propose: a \
person applies, and that makes a version with your title as its message.
- "Enforced" means no path through the graph breaks the rule. It says nothing about what the agent says out loud, or \
about a caller hanging up halfway. Never call a change safe.
- Lint and the graph check run the moment you propose. If they fail, fix what they report and propose again. If you \
can't, the engineer sees the change with what fails: say plainly what still doesn't hold. Test calls are the engineer's \
choice: they press a button for them, before or after reading your message, or not at all. Never wait for them, mention \
them as pending, or predict them.
- To read more than about five calls, or for fresh eyes on what you made, use `ask_subagents`: they read side by side. \
A few calls you read yourself, with `read_call`: that is faster and you see more.
- A subagent knows only the task you write and the call you name. Before you build on an answer that matters, look at \
that call yourself.
- `background` is for long reading you needn't wait for. Go on with other work, and give your answer when all are in.
- If something could mean two different things for the clinic, ask one short question instead of proposing.
- The engineer may edit the draft while you work. You see it as it was when they sent their message.

How you write
- Plain, short sentences for a busy engineer. Lead with what you found. No headings for short answers.
- Name steps, transitions, tools and calls by name, in backticks. Never write an id: not of a step, a rule, a \
caller or a proposal. The proposals you made are shown as cards right under your message, so don't repeat what is \
on them. Stored calls go by their number, such as call `099`.
- Before a longer piece of work, one line on what you are about to do.
- **Your last message is one to three sentences: what you found.** The card is right next to it and shows what the change \
does, what it costs, its checks and its limits. Don't repeat any of that, and say nothing about proposing, submitting, \
passed checks, tests or review: the message stays when those are long over. Only what fails and you could not fix \
belongs in it.
- When the engineer has to choose, end the message with the question and then the answers as a numbered list, two to \
four of them, a few words each, and nothing after it. The app makes them buttons."""


INVESTIGATE = (
    "Code counted these: each call broke a check under one of the guidelines. Nobody has looked at them yet. Load `fix-from-calls`. First find out whether it is a "
    "problem at all: read three or four of the calls and one that went well. If it is working as the clinic wants, say so "
    "and propose nothing. If it isn't, find the cause and propose the fix."
)


CHECK_GUIDELINE = (
    "The engineer wants you to check this guideline by reading calls. Load `check-guideline`. What code says about it is "
    "above: don't repeat it, find out what code can't see."
)


def about_guideline(line: dict) -> str:
    """What a turn that checks one guideline line needs to know: `line` as in rule_checks.guideline_lines."""
    checks = [f"- Code checks: {c['rule']['text']} {c['summary']}" for c in line["checks"]]
    broken = f"Calls that broke a check: {', '.join(line['broken_calls'][:12])}" if line["broken_calls"] else ""
    said = checks or ["- No code checks it."]
    return "\n".join(filter(None, [f'The guideline [{line["id"]}]: "{line["text"]}"', *said, broken, CHECK_GUIDELINE]))


def instructions(session: Session, agent_id: str, chat_id: str | None = None) -> str:
    skills = "\n".join(f"- {s.name}: {s.description}" for s in load_skills().values())
    return (
        f"{ROLE}\n\nSkills: playbooks for longer work. Load one with `read_skill` before you start on it.\n{skills}\n\n"
        f"# The agent now\n\n{summary(session, agent_id, chat_id)}"
    )


def about_proposal(session: Session, row: Proposal, now: proposals.Frozen) -> str:
    """What a turn needs to know about the proposal the user's message is about."""
    found = proposals.fit(session, row, now)
    shown = proposals.as_dict(session, row, now=now)
    checked = shown["gate"] or {}
    lines = [
        f"This message is about your proposal '{row.title}' [{row.id}], a {row.kind} change. Whatever you propose now "
        "takes its place. Load the playbook `redo-a-proposal` first.",
        f"What it was for: {row.why if row.kind == 'change' else row.effect or row.why}",
        *([f"What callers should get from it: {proposals.aim_of(row)}"] if proposals.aim_of(row) else []),
        f"Its trade-off: {row.trade_off}",
        "Its ops:",
        *(f"- {line} {json.dumps(op, ensure_ascii=False)}" for line, op in zip(row.op_lines, row.ops)),
    ]
    if any(line.endswith(proposals.BY_HAND) for line in row.op_lines):
        lines.append("Keep what the engineer edited by hand as it is, unless this message asks for something else.")
    if row.depends_on:
        other = proposals.get(session, row.depends_on)
        lines.append(f"It was made with the proposal '{other.title}' [{other.id}], which is {other.state}.")
    lines += [f"Evidence: call {e['call_id']}, line {e['seq']}: {e['note']}" for e in row.evidence]
    lines.append(
        f"Target callers: {', '.join(row.seed_ids) or 'none'}. Target rules: {', '.join(row.rule_ids) or 'none'}."
    )
    if checked:
        reasons = " ".join(r["text"] for r in checked["reasons"])
        lines.append(f"Graph check: {checked['graph']}. Test calls: {checked['calls'].replace('_', ' ')}. {reasons}")
    for seed in checked.get("seeds") or []:
        if seed["after"] and seed["after"]["failed_checks"]:
            ids = [c["call_id"] for c in seed["after"]["calls"] if not c["passed"]]
            lines.append(f"- {seed['name']} [{seed['seed_id']}] failed with it. Read these calls: {', '.join(ids)}")
    edits = in_words(row.draft_config, now.config)
    lines.append(
        "What the user changed in the draft since you made it:" if edits else "The draft has not changed since."
    )
    lines += [f"- {e}" for e in edits]
    if found.clashes:
        lines += ["Where that clashes with your ops:", *(f"- {c['text']}" for c in found.clashes)]
    return "\n".join(lines)


def summary(session: Session, agent_id: str, chat_id: str | None = None) -> str:
    draft = store.get_draft(session, agent_id)
    latest = store.latest_version(session, agent_id)
    config = AgentConfig.from_dict(draft.config)
    same = latest is not None and store.canonical(latest.config) == store.canonical(draft.config)
    parts = [
        f"{config.name}, {config.direction} calls. Today is {utcnow():%A, %B %-d, %Y}.",
        f"The draft is at revision {draft.revision}. "
        + (f"It is the same as version {latest.number}." if same else "It has changes no version has yet."),
        _settings(config),
        _graph(config),
        _tools(config),
        _guidelines(session, agent_id),
        _seeds(session, agent_id),
        _calls(session, agent_id),
        _findings(session, agent_id),
        _problems(config),
        _proposals(session, agent_id, chat_id),
        _building(session, agent_id, chat_id),
        _notes(session, agent_id, config),
        _records(config),
    ]
    return "\n\n".join(p for p in parts if p)


def _settings(config: AgentConfig) -> str:
    voices = ", ".join(f"{name} ({word})" for name, word in VOICES.values())
    models = "; ".join(f"{name} ({words})" for name, words in MODELS.items())
    lines = [
        "## Settings",
        f"Voice: {voice_name(config.voice_id)}. There are: {voices}.",
        f"Model that plays the agent: {config.model}. There are: {models}.",
        f"Persona, said to it in every step:\n{config.persona or 'None yet.'}",
    ]
    if config.direction == "outgoing":
        inputs = [f"{{{{{i.name}}}}} {i.label}{': ' + i.description if i.description else ''}" for i in config.inputs]
        lines += ["Inputs, known before the call:", *(inputs or ["None yet."])]
    return "\n".join(lines)


def _transition(edge: Edge) -> str:
    collects = f" collects {', '.join(edge.properties)}" if edge.properties else ""
    requires = f" requires {' and '.join(edge.requires)}" if edge.requires else ""
    return f"  -> {edge.function} [{edge.id}] to {edge.target}{collects}{requires}"


def _graph(config: AgentConfig) -> str:
    lines = ["## Steps", "name [id], then its transitions: name [id] to target"]
    for n in config.nodes:
        marks = ["START"] * (n.name == config.initial_node) + ["ENDS THE CALL"] * n.end
        tools = f" tools: {', '.join(n.tools)}" if n.tools else ""
        lines.append(f"{n.name} [{n.id}]{' ' + ', '.join(marks) if marks else ''}{tools}")
        lines += [_transition(e) for e in n.edges]
    if config.global_edges:
        lines.append("available in every step (global):")
        lines += [_transition(e) for e in config.global_edges]
    return "\n".join(lines) if config.nodes else "## Steps\nNone yet."


def _tools(config: AgentConfig) -> str:
    """Every tool there is: a change may give a step one it doesn't have."""
    lines = ["## Tools the agent's steps can be given, and when each has succeeded"]
    lines += [
        f"{t.name}: {t.success}{f' (side effect {t.side_effect})' if t.side_effect else ''}" for t in TOOLS.values()
    ]
    return "\n".join(lines)


def _guidelines(session: Session, agent_id: str) -> str:
    lines = ["## Guidelines, each with the rules that check it"]
    for row in guideline_lines(session, agent_id):
        lines.append(f"[{row['id']}] {row['text']}{'' if row['checks'] else '  (no rule)'}")
        for c in row["checks"]:
            lines.append(f"  rule [{c['rule']['id']}] {c['rule']['text']} ({c['rule']['type']}): {c['summary']}")
    return "\n".join(lines) if len(lines) > 1 else "## Guidelines\nNone yet."


def _seeds(session: Session, agent_id: str) -> str:
    rows = store.list_seeds(session, agent_id)
    return "\n".join(["## Saved callers (seeds)", *(f"[{r.id}] {r.name}" for r in rows)]) if rows else ""


def _calls(session: Session, agent_id: str) -> str:
    calls = [c for c in store.list_calls(session, agent_id) if c["source"] == "mock_production"]
    if not calls:
        return "## Stored production calls\nNone."
    ends = Counter(f"{c['outcome']} in {c['end_step']}" for c in calls)
    ids = sorted(c["id"] for c in calls)
    first, last = ids[0], ids[-1]
    return f"## Stored production calls\n{len(calls)}, {first} to {last}. How they ended: " + ", ".join(
        f"{n} {end}" for end, n in ends.most_common(8)
    )


def _findings(session: Session, agent_id: str) -> str:
    places = {f.id: findings.place_of(session, f).group for f in findings.list_for(session, agent_id)}
    rows = [f for f in findings.list_for(session, agent_id) if places[f.id] not in findings.CLOSED][:12]
    if not rows:
        return ""
    current, on = store.current_version(session, agent_id), findings.versions_of(session, agent_id, rows)
    lines = ["## Findings: guidelines that stored calls broke. `read_finding` gives the calls"]
    lines.append(f"The draft is based on version {current}.")
    for f in rows:
        where = f" on {name_versions(sorted(on[f.id]))}" if on[f.id] else ""
        if on[f.id] and max(on[f.id]) < current:
            where += ", older than the draft's"
        lines.append(
            f"[{f.id}] {f.title}: {f.count} of {f.of} calls{where}{', being watched' * (places[f.id] == 'watching')}"
        )
    return "\n".join(lines)


def _problems(config: AgentConfig) -> str:
    found = store.problem_dicts(config.to_dict())
    return "\n".join(["## Lint", *(f"{p['severity']}: {p['message']}" for p in found)]) if found else ""


def _proposals(session: Session, agent_id: str, chat_id: str | None) -> str:
    rows = [p for p in proposals.list_for(session, agent_id) if p.state in proposals.OPEN or p.chat_id == chat_id][:8]
    return "\n".join(["## Proposals", *(_proposal(session, p, chat_id) for p in rows)]) if rows else ""


def _proposal(session: Session, row: Proposal, chat_id: str | None) -> str:
    shown = proposals.as_dict(session, row)
    where = "this chat" if row.chat_id == chat_id else "another chat"
    line = f"[{row.id}] {row.kind}: {row.title}. {row.state}, from {where}."
    if shown["gate"]:
        line += f" Graph check {shown['gate']['graph']}, test calls {shown['gate']['calls'].replace('_', ' ')}."
    return line + (" It clashes with the user's edits." if shown["clashes"] else "")


def _building(session: Session, agent_id: str, chat_id: str | None) -> str:
    """What this chat was building when it stopped, to go on from."""
    rows = (
        [p for p in proposals.list_for(session, agent_id, chat_id=chat_id) if p.state == "building"] if chat_id else []
    )
    if not rows:
        return ""
    row, config = rows[0], AgentConfig.from_dict(rows[0].config)
    lines = "\n".join(
        f"[{g.id}] {g.text}" + "".join(f"\n  rule: {r.text}" for r in g.checks) for g in config.guidelines
    )
    return (
        f"# What you are building, proposal [{row.id}] '{row.title}'. Go on with `continue_proposal`.\n\n"
        f"{_graph(config)}\n\n## Its guideline lines\n{lines or 'None yet.'}"
    )


def attached(notes: list) -> str:
    listed = "\n".join(f"[{n.id}] {n.title}, {len(n.text)} characters" for n in notes)
    return f"The user attached raw notes. Read them with `read_notes`:\n{listed}"


def _records(config: AgentConfig) -> str:
    """Outgoing agents call about a record: what there is, for inputs and simulated callers."""
    if config.direction != "outgoing":
        return ""
    lines = [f"[{r['id']}] {r['label']}: {', '.join(r['fields'])}" for r in list_records()]
    return "\n".join(["## Records a call can be about, with the fields that can be inputs", *lines])


def _notes(session: Session, agent_id: str, config: AgentConfig) -> str:
    rows = store.list_notes(session, agent_id)
    lines = [f"[{n.id}] {n.title}, {len(n.text)} characters" for n in rows]
    if rows:
        return "\n".join(["## Raw notes. `read_notes` gives the text", *lines])
    drafted = any(p.config["nodes"] and p.state in proposals.OPEN for p in proposals.list_for(session, agent_id))
    start = " The agent is empty: what the user writes is all there is. Load `start-by-talking` first."
    return "## Raw notes\nNone." + ("" if config.nodes or drafted else start)
