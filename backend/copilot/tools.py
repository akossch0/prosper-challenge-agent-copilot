#
# What the copilot can do: read, check, simulate, propose. The public async methods of Toolbox are
# the tools; their signatures and docstrings are what the model sees.
#
# There is no tool that applies, discards or saves to the draft, on purpose. And nothing here may
# show the mock calls' answer labels (CallTruth) or the caller's script they were generated from
# (Call.persona, Call.meta): call data leaves through texts.py only.
#

from __future__ import annotations

import asyncio
import functools
import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, ValidationError
from sqlmodel import Session

from agent_builder.edit_rows import edit_rows
from agent_builder.rules import check_graph
from agent_builder.schema import AgentConfig, Guideline, Rule
from app import costs, store, trace
from app.db import session_scope
from app.launch import LaunchError
from app.models import Call, Proposal, SeedRun
from app.rule_checks import on_versions, over_calls, sentence
from app.settings import SUBAGENT_MODEL
from harness.seeds import SeedSpec, run_seed, seed_hash, spec_of

from . import callers, checks, findings, gate, numbers, proposals, rule_ideas
from .edits import meet, touched
from .judging import judge_call
from .ops import AnyOp, GraphOp, GuidelineOp, OpError, RuleOp, compile_ops, same_ids, with_ids
from .runtime import Runtime, Tool, ToolResult, Usage, tool_run
from .skills import load_skills
from .subagents import INSTRUCTIONS, MAX_PARALLEL, MAX_TASKS, Answer, Job, SubagentTask, Team, looking
from .texts import agent_text, call_line, call_text, caller_name, ending, step_text, ways_out, worked

MAX_REHEARSALS = 3  # calls the copilot may make in a turn; the test calls are the engineer's
MAX_LISTED = 25
MAX_REFUSED = 2  # a proposal that fails its checks goes back to the copilot this often in a turn; then it is shown

# What a live model gets.
OFFERED = (
    "read_skill",
    "read_step",
    "read_call",
    "search_calls",
    "read_notes",
    "read_finding",
    "read_numbers",
    "read_versions",
    "check_rule",
    "try_change",
    "ask_subagents",
    "simulate",
    "save_caller",
    "propose",
    "propose_restore",
    "draft_rules_apart",
)
# What a subagent gets: nothing that writes, simulates, proposes or starts others.
READ_ONLY = (
    "read_step",
    "read_call",
    "search_calls",
    "read_notes",
    "read_finding",
    "read_numbers",
    "read_versions",
    "check_rule",
)
# One tool per kind of change. The recorded turns call them; a live model gets `propose`.
OLD = ("propose_rules", "propose_guidelines", "propose_change", "build_agent")


class Problem(Exception):
    """The tool can't do that; the message tells the model why."""


class _NotShown(Exception):
    """A finished proposal failed its checks, and the copilot can still fix it. Nothing of it is stored."""


class Evidence(BaseModel):
    call_id: str
    seq: Optional[int] = Field(default=None, description="The number at the start of the line in read_call.")
    note: str = Field(description="What this shows, in a few words.")


class Toolbox:
    """The tools of one copilot turn.

    They all work on `frozen`, the draft as it was when the turn began: the user may edit meanwhile, and what the
    copilot reads, tries and proposes has to be about one and the same agent. `about` is the proposal the user's
    message is about: what this turn proposes takes its place."""

    def __init__(
        self,
        agent_id: str,
        chat_id: Optional[str] = None,
        *,
        frozen: Optional[proposals.Frozen] = None,
        about: Optional[str] = None,
        ask: Optional[Callable[[str, str, type], Awaitable[tuple[Any, Usage]]]] = None,
        runtime: Optional[Runtime] = None,
    ):
        self.agent_id, self.chat_id, self.about = agent_id, chat_id, about
        if frozen is None:
            with session_scope() as s:
                frozen = proposals.Frozen.now(s, agent_id)
        self.frozen = frozen
        self.simulation_costs: list[Optional[float]] = []
        self.ask = ask  # (instructions, prompt, shape) -> (answer, usage): a model that knows nothing of this chat
        self.asked: list[Usage] = []
        self.runtime = runtime  # runs the subagents
        self.slots = asyncio.Semaphore(MAX_PARALLEL)  # over all the subagents of the turn
        self.spent_by_subagents: list[Usage] = []
        self.rehearsals = 0
        self.refused = 0
        self.ids: dict[tuple, str] = {}  # new steps keep their id through the turn (ops.same_ids)

    def tools(self) -> list[Tool]:
        return [_guarded(getattr(self, name), self.ids) for name in OFFERED]

    # ---- read ------------------------------------------------------------------------------

    async def read_skill(self, name: str) -> ToolResult:
        """Load a playbook from the list of skills."""
        skill = load_skills().get(name)
        if skill is None:
            raise Problem(f"There is no skill '{name}'. There are: {', '.join(load_skills())}.")
        return ToolResult(skill.text, skill.description)

    async def read_step(self, step: str, in_proposal: Optional[str] = None) -> ToolResult:
        """Everything about one step of the draft: its instructions, and each transition with when it is taken and
        what it collects. `step` is its name or id. `in_proposal`: read it in that proposal instead."""
        config = self._agent(in_proposal)
        node = next((n for n in config.nodes if step in (n.name, n.id)), None)
        if node is None:
            raise Problem(f"There is no step '{step}'. The steps are: {', '.join(n.name for n in config.nodes)}.")
        return ToolResult(step_text(node), ways_out(node), {"step_ids": [node.id]})

    async def read_call(self, call_id: str) -> ToolResult:
        """One stored call from start to end: every line said, step entered, tool run with its result, and transition
        taken or refused. `call_id` may be the full id or just its number, such as "099"."""
        with session_scope() as s:
            call = self._call(s, call_id)
            text = call_text(call, trace.load_trace(s, call.id))
            turns = text.count(" agent: ") + text.count(" caller: ")
            summary = f"{turns} lines, {ending(call)}"
            return ToolResult(text, summary, {"call_ids": [call.id]})

    async def search_calls(
        self,
        entered_step: Optional[str] = None,
        took_transition: Optional[str] = None,
        end_step: Optional[str] = None,
        outcome: Optional[Literal["completed", "hung_up", "error", "max_turns"]] = None,
        tool_succeeded: Optional[str] = None,
        tool_not_succeeded: Optional[str] = None,
        said: Optional[str] = None,
        source: Literal["production", "test"] = "production",
    ) -> ToolResult:
        """Find stored calls that match every filter given: a step entered, a transition taken, how the call ended, a
        tool that succeeded, a tool that did not succeed in the call (never called, or it failed), or words said by
        either side. Gives the count and up to 25 calls, one line each. Names, not ids."""
        with session_scope() as s:
            rows = [
                c
                for c in store.list_calls(s, self.agent_id)
                if (c["source"] == "mock_production") == (source == "production") and c["outcome"]
            ]
            found = []
            for row in sorted(rows, key=lambda c: c["id"]):
                call = store.get_call(s, row["id"])
                if outcome and call.outcome != outcome or end_step and call.end_step != end_step:
                    continue
                t = trace.load_trace(s, call.id)
                taken = {e["function"] for e in t["events"] if e["type"] == "prosper.transition"}
                succeeded = worked(t["events"])
                if (
                    (entered_step and entered_step not in t["path"])
                    or (took_transition and took_transition not in taken)
                    or (tool_succeeded and tool_succeeded not in succeeded)
                    or (tool_not_succeeded and tool_not_succeeded in succeeded)
                    or (said and not any(said.lower() in x["text"].lower() for x in t["turns"]))
                ):
                    continue
                found.append((call.id, call_line(call, t)))
        lines = [line for _, line in found[:MAX_LISTED]]
        more = f"\n... and {len(found) - MAX_LISTED} more" if len(found) > MAX_LISTED else ""
        return ToolResult(
            f"{len(found)} of {len(rows)} calls match.\n" + "\n".join(lines) + more,
            f"{len(found)} of {len(rows)} calls match",
            {"call_ids": [i for i, _ in found[:MAX_LISTED]]},
        )

    async def read_notes(self, note_id: Optional[str] = None) -> ToolResult:
        """The clinic's raw notes as they were pasted: one, or all of them."""
        with session_scope() as s:
            notes = [n for n in store.list_notes(s, self.agent_id) if note_id in (None, n.id)]
        if not notes:
            raise Problem("There is no such note." if note_id else "There are no raw notes.")
        text = "\n\n".join(f"# [{n.id}] {n.title}\n{n.text}" for n in notes)
        return ToolResult(text, ", ".join(n.title for n in notes))

    async def read_finding(self, finding_id: str) -> ToolResult:
        """Which guideline was broken, and in which calls."""
        with session_scope() as s:
            row = findings.get(s, finding_id)
            if row.agent_id != self.agent_id:
                raise Problem(f"This agent has no finding '{finding_id}'.")
            calls = [c["call_id"] for c in row.calls]
            return ToolResult(findings.in_words(s, row), row.title, {"call_ids": calls, "step_ids": row.step_ids})

    async def read_numbers(self, step: Optional[str] = None) -> ToolResult:
        """Counts over the stored production calls, per step: how many reached it, hung up there, came back to it, or
        left it after a tool had failed, and how long they stay. With `step` you also get the calls."""
        with session_scope() as s:
            by_version = findings.cases_of(s, self.agent_id)
        if not by_version:
            raise Problem("There are no stored production calls.")
        latest = max(by_version)
        with session_scope() as s:
            config = AgentConfig.from_dict(store.get_version(s, self.agent_id, latest).config)
        text = numbers.in_words(by_version[latest], config, step)
        return ToolResult(f"On version {latest}: {text}", f"{len(by_version[latest])} calls")

    async def read_versions(self, number: Optional[int] = None) -> ToolResult:
        """The saved versions, newest first: when each was made, its message, and what it changed. With `number`: that
        version's edits in full, with the text before and after."""
        with session_scope() as s:
            rows = [store.get_version(s, self.agent_id, number)] if number else store.list_versions(s, self.agent_id)
            told = [
                store.version_summary(s, v, with_edits=True, with_config=number is not None, for_copilot=True)
                for v in sorted(rows, key=lambda v: -v.number)
            ]
        if not told:
            raise Problem("There are no versions yet.")
        lines = []
        for v in told:
            by = "you" if v["author"] == "copilot" else "the engineer"
            lines.append(f"Version {v['number']}, {v['created_at'][:16].replace('T', ' ')}, by {by}: {v['message']}")
            if v["edits"]:
                config = AgentConfig.from_dict(v["config"]) if number else None
                lines += [
                    f"- {_edit_text(row, config)}" for part in ("agent", "guidelines") for row in v["edits"][part]
                ]
        n = len(told)
        summary = f"Version {number}" if number else f"{n} version{'' if n == 1 else 's'}"
        return ToolResult("\n".join(lines), summary)

    # ---- check -----------------------------------------------------------------------------

    async def check_rule(self, rule: Rule, in_proposal: Optional[str] = None) -> ToolResult:
        """Check a rule, saved or only an idea: can the draft's graph break it, by which shortest path, and which stored
        production calls did. Steps and transitions by name or id. `in_proposal`: check that proposal's graph instead."""
        rule = rule.model_copy(update={"id": rule.id or "idea"})
        with session_scope() as s:
            config = self._agent(in_proposal)
            rule = with_ids(config, rule)
            found = check_graph(rule, config)
            calls = over_calls(s, self.agent_id, [rule]).get(rule.id)
        text = f"On the graph: {_graph_line(found)}"
        summary = found.status.replace("_", " ")
        refs: dict[str, Any] = {}
        if calls and calls["checked"]:  # a new agent has no calls yet
            sides = [("", calls)]
            if calls["outside"]:
                sides = [(" that end in a good ending", calls), (" that ended another way", calls["outside"])]
            for which, row in sides:
                text += (
                    f"\nStored calls{on_versions(calls)}{which}: it applies to {row['triggered']}, "
                    f"{row['kept']} kept it, {row['violated']} broke it."
                )
                text += "".join(f"\n- {v['call_id']}, line {v['seq']}: {v['reason']}" for v in row["violations"])
            if calls["other_versions"]:
                text += f"\nNo call broke it on: version {', '.join(map(str, calls['other_versions']))}."
            text += f"\nWhat the engineer will read: {sentence(rule, config, found, calls)}"
            broken = [v["call_id"] for _, row in sides for v in row["violations"]]
            applies = sum(row["triggered"] for _, row in sides)
            summary += f", {len(broken)} of {applies} calls broke it"
            refs = {"call_ids": broken}
        return ToolResult(text, summary[0].upper() + summary[1:], refs)

    async def try_change(
        self, ops: list[AnyOp], rules: Optional[list[Rule]] = None, rules_from: Optional[str] = None
    ) -> ToolResult:
        """Try edits on the draft without proposing them: does it still lint, and is each rule enforced before and after?
        `rules` adds rules that are only an idea; `rules_from` puts another proposal in first, by its id."""
        with session_scope() as s:
            before = self._with_rules(s, rules, rules_from)
        edit = compile_ops(before, "change", ops)
        old = {p["message"] for p in store.problem_dicts(before.to_dict())}
        new = [p for p in store.problem_dicts(edit.config.to_dict()) if p["message"] not in old]
        lines = ["What it does:", *(f"- {line}" for line in edit.lines)]
        lines += ["Lint: " + ("nothing new" if not new else "")]
        lines += [f"- {p['severity']}: {p['message']}" for p in new]
        lines.append("Rules:")
        lost = held = 0
        for rule in edit.config.rules:
            was, now = check_graph(rule, before), check_graph(rule, edit.config)
            lost += was.status == "enforced" and now.status != "enforced"
            held += now.status == "enforced"
            lines.append(f"- {rule.text} Before: {was.status.replace('_', ' ')}. After: {_graph_line(now)}")
        errors = sum(p["severity"] == "error" for p in new)
        summary = f"{errors} new errors" if errors else f"{len(new)} new warnings" if new else "No new problems"
        summary += (
            f", {lost} guideline checks lost" if lost else f", {held} of {len(edit.config.rules)} guideline checks hold"
        )
        return ToolResult("\n".join(lines), summary, ok=not errors)

    # ---- subagents -------------------------------------------------------------------------

    async def ask_subagents(
        self,
        doing: str,
        done: str,
        tasks: list[SubagentTask],
        counts: Optional[str] = None,
        background: bool = False,
    ) -> ToolResult:
        """Have up to 24 subagents read for you, 8 at a time. Each gets one task, reads and answers in a few sentences.
        They know nothing of this chat, and can only read. For a call give its number in `call`: the subagent gets its
        transcript and the agent it ran on. Without one it sees the draft.

        `doing` and `done`: the line the engineer sees while they work and after, with how many there are: "Reading 8
        calls", "Read 8 calls". `counts`: what to count, at most 5 words that read on after a number, starting with a
        verb: "lost their appointment" is shown as "2 lost their appointment". Each then also says whether that is so in
        its case. What exactly counts goes in the task.

        You get every answer. With `background` it returns at once: go on with other work, and each answer reaches you
        as a message."""
        if not 1 <= len(tasks) <= MAX_TASKS:
            raise Problem(f"Give 1 to {MAX_TASKS} tasks.")
        if counts and len(counts.split()) > 5:
            raise Problem("`counts` has at most 5 words and starts with a verb: 'lost their appointment'.")
        if self.runtime is None:
            raise Problem("No subagents are available.")
        with session_scope() as s:
            jobs = [self._job(s, t) for t in tasks]
        if all(j.call_id for j in jobs):  # "Reading" alone says nothing
            calls = f"{len(jobs)} call{'' if len(jobs) == 1 else 's'}"
            doing, done = (w if " " in w.strip() else f"{w.strip()} {calls}" for w in (doing, done))
        run = tool_run()

        def ended(line: str) -> None:
            if background:
                run.say(f"[from the app] A subagent finished, {team.ended} of {len(jobs)} so far. {line}")

        team = Team(
            jobs,
            answer=self._subagent,
            doing=doing,
            done=done,
            counts=counts,
            background=background,
            slots=self.slots,
            on_change=run.progress,
            on_end=ended,
        )
        refs = {"call_ids": [j.call_id for j in jobs if j.call_id]}
        if background:
            run.go_on(team.run())
            n = len(jobs)
            started = (
                f"{n} subagent{' works' if n == 1 else 's work'} in the background. Each answer comes as a message."
            )
            return ToolResult(started, refs=refs)
        await team.run()
        return ToolResult(team.text(), team.count() or "", refs, ok=bool(team.finished))

    def _job(self, session: Session, task: SubagentTask) -> Job:
        if task.call is None:
            if not task.title:
                raise Problem("Give every task without a call a `title`.")
            instructions = f"{INSTRUCTIONS}\n\n{agent_text(self._draft())}"
            return Job(task.title, task.task, instructions, f"YOUR TASK\n{task.task}")
        call = self._call(session, task.call)
        text = call_text(call, trace.load_trace(session, call.id))
        number = re.search(r"-(\d+)$", call.id)
        name = task.title or caller_name(call) or (f"Call {number[1]}" if number else "A test call")
        return Job(
            name,
            task.task,
            f"{INSTRUCTIONS}\n\n{agent_text(AgentConfig.from_dict(store.call_config(session, call)))}",
            f"THE CALL\n{text}\n\nYOUR TASK\n{task.task}",
            call_id=call.id,
            number=int(number[1]) if number else None,
            read=[text],
        )

    async def _subagent(self, job: Job, shape: type[Answer]) -> Answer:
        tools = looking([_guarded(getattr(self, name), self.ids) for name in READ_ONLY], job)
        said, _ = await self.runtime.answer(
            SUBAGENT_MODEL,
            job.instructions,
            job.prompt,
            shape,
            effort="low",
            tools=tools,
            spent=self.spent_by_subagents,
        )
        return said

    # ---- simulate --------------------------------------------------------------------------

    async def simulate(
        self,
        saved_callers: Optional[list[str]] = None,
        new_callers: Optional[list[SeedSpec]] = None,
        ops: Optional[list[AnyOp]] = None,
        rules_from: Optional[str] = None,
        in_proposal: Optional[str] = None,
        runs: int = 1,
    ) -> ToolResult:
        """Have simulated callers call the agent, each played by another model, all at once. Without `ops` they call the
        draft; with `ops` the draft with those edits; with `in_proposal` the agent that proposal makes. Name saved
        callers by id, or describe new ones. Each call is checked against what the caller expects and the agent's rules
        (with the proposal `rules_from` in it, if you name one), and read by somebody who doesn't know what you changed.
        You have 3 new calls for the whole turn, about a minute each; calls a saved caller already made on the same agent
        are free. Use them for the caller this is about, on exactly the change you will propose: those count for the
        engineer's test. Read a call with read_call to see what happened in it."""
        with session_scope() as s:
            before = self._agent(in_proposal) if in_proposal else self._with_rules(s, None, rules_from)
            callers = [(i, self._seed(s, i)) for i in saved_callers or []]
            config = compile_ops(before, "change", ops).config if ops else before
            for spec in new_callers or []:
                self._check_seed(s, spec, config)  # they may expect an end step the change adds
        callers += [("new", spec) for spec in new_callers or []]
        if not callers:
            raise Problem("Name at least one caller.")
        errors = [p["message"] for p in store.problem_dicts(config.to_dict()) if p["severity"] == "error"]
        if errors:
            raise Problem("It has errors, so it can't take calls: " + " ".join(errors))
        jobs = [(i, spec, n) for i, spec in callers for n in range(max(1, runs))]
        with session_scope() as s:
            new = sum(n >= len(self._made(s, config, spec)) for _, spec, n in jobs)
        if self.rehearsals + new > MAX_REHEARSALS:
            left = MAX_REHEARSALS - self.rehearsals
            raise Problem(f"That needs {new} new calls and you have {left} of {MAX_REHEARSALS} left in this turn.")
        self.rehearsals += new
        done = await asyncio.gather(*(self._simulate(config, *job) for job in jobs), return_exceptions=True)
        lines, ids, passed = [], [], 0
        for (_, spec, _n), result in zip(jobs, done):
            if isinstance(result, BaseException):
                if not isinstance(result, LaunchError):
                    raise result
                lines.append(f"- {spec.name}: could not start. {result.message}")
                continue
            call_id, line, failed = result
            ids.append(call_id)
            passed += not failed
            lines.append(f"- {spec.name}: {'passed' if not failed else 'FAILED: ' + '; '.join(failed)}\n  {line}")
        where = "your change" if ops or in_proposal else "the draft"
        summary = f"{passed} of {len(jobs)} calls went well"
        return ToolResult(f"On {where}, {summary}.\n" + "\n".join(lines), summary, {"call_ids": ids})

    def _made(self, session: Session, config: AgentConfig, spec: SeedSpec) -> list[str]:
        ids = store.seed_runs(
            session, agent_id=self.agent_id, config_hash=store.config_hash(config), seed_hash=seed_hash(spec)
        )
        return [i for i in ids if store.get_call(session, i).outcome not in (None, "error")]

    async def _simulate(self, config: AgentConfig, seed_id: str, spec: SeedSpec, n: int) -> tuple[str, str, list[str]]:
        """The n-th call of this caller on this agent: one it already made, if there is one."""
        with session_scope() as s:
            made = self._made(s, config, spec)
        if n < len(made):
            call_id = made[n]
        else:
            call_id = await run_seed(
                self.agent_id, config, spec, seed_id=seed_id, purpose="rehearsal", meta={"chat_id": self.chat_id}
            )
            with session_scope() as s:
                self.simulation_costs.append(s.get(SeedRun, call_id).cost_usd)
        found = await judge_call(call_id, spec, config, config.rules)
        self.simulation_costs.append(found.cost_usd)
        with session_scope() as s:
            line = call_line(store.get_call(s, call_id), trace.load_trace(s, call_id))
        return call_id, line, [p["text"] for p in found.problems]

    async def save_caller(
        self, caller: SeedSpec, in_proposal: Optional[str] = None, for_list: bool = False
    ) -> ToolResult:
        """Write down a simulated caller for the problem, to name in `target_callers`: the case that failed, or a kind of
        caller none of the saved ones covers. The engineer's test calls use it, and it is kept for later changes when they
        apply yours. Give them every fact they can be asked for, and no weekday or date of an appointment they have: that
        is looked up when they call. Expected end steps are step ids or names. `in_proposal`: the proposal whose end
        steps it expects. `for_list`: only when the engineer asked for test callers themselves. It is in their list of test
        callers at once, without a proposal."""
        with session_scope() as s:
            self._check_seed(s, caller, self._agent(in_proposal))
            seed = store.create_seed(s, self.agent_id, caller.model_dump(), created_by="copilot", kept=for_list)
            if for_list:
                s.commit()
                callers.announce(seed.id)
            return ToolResult(f"Written down as {seed.id}.", caller.name, {"seed_ids": [seed.id]})

    # ---- propose ---------------------------------------------------------------------------

    async def propose(
        self,
        title: str,
        ops: list[AnyOp],
        why: str,
        risk: str,
        aim: str = "",
        evidence: Optional[list[Evidence]] = None,
        target_callers: Optional[list[str]] = None,
        target_rules: Optional[list[str]] = None,
        continue_proposal: Optional[str] = None,
        finished: bool = True,
    ) -> ToolResult:
        """Propose a change to any part of the agent, all of it in one: steps, transitions, texts, voice, model, inputs,
        guideline lines and the rules that check them. It takes the place of your open proposal in this chat.

        `title`: what it does, as the message of the version it becomes: "Ask for the date of birth first". At most 60
        characters. `why`: one sentence, the problem with its number: "Confirmed moves left the old appointment booked in 3
        of 18 calls." `risk`: under 20 words, who pays for it and how. `aim`: what is different for
        callers then, in one or two short sentences: "New patients reach the front desk. They no longer give a date of
        birth." For a new agent, what it does for them. Needed when steps or transitions change. `target_callers`: ids of the saved callers it is
        about, needed when steps or transitions change; the engineer can have them call before and after. `target_rules`:
        ids of the rules it is meant to enforce.

        Lint and the graph check run at once. If they fail, you get the reasons and the engineer sees nothing yet: fix it
        and propose again, with all of its ops.

        For a big change, such as a first draft, send a first part with `finished` false, then the next parts with
        `continue_proposal` set to its id and only the new ops, and `finished` true with the last. The engineer watches it
        grow. Give `title`, `why`, `risk` and `aim` each time, as they are true by then. Add guideline lines first, with ids you
        choose, such as gl_verify: `from_lines` and rules name them. Add steps before the transitions between them."""
        if len(title) > 60:
            raise Problem(f"The title has {len(title)} characters. Use at most 60.")
        try:
            with session_scope() as s:
                texts = {"title": title, "why": why, "trade_off": risk, "effect": aim}
                if continue_proposal:
                    row = self._mine(s, continue_proposal)
                    for name, text in texts.items():
                        setattr(row, name, text or getattr(row, name))
                    for name, ids in (("seed_ids", target_callers), ("rule_ids", target_rules)):
                        if ids:
                            setattr(row, name, ids)
                    if evidence:
                        row.evidence = self._evidence(evidence)
                    for seed_id in row.seed_ids:
                        self._seed(s, seed_id)
                    row = proposals.extend(s, row.id, ops)
                else:
                    row = proposals.create(
                        s,
                        self.agent_id,
                        kind="change",
                        ops=ops,
                        chat_id=self.chat_id,
                        frozen=self.frozen,
                        seed_ids=target_callers,
                        rule_ids=target_rules,
                        evidence=self._evidence(evidence or []),
                        **texts,
                    )
                if finished:
                    self._finish(s, row.id)
                    self._check_complete(s, row)
                old = self._replace_open(s, row)
        except _NotShown as e:
            self.refused += 1
            return ToolResult(f"Not shown yet. Fix it and propose again.{e}", "Its checks failed", ok=False)
        self._announce(old)
        return self._proposed(row, finished, [])

    async def propose_restore(self, version: int, why: str) -> ToolResult:
        """Propose going back to a saved version, all of it: everything changed since then goes. For taking back a single
        change that has others after it, use `propose` with the ops that undo it. `why`: one sentence."""
        with session_scope() as s:
            row = proposals.create(
                s,
                self.agent_id,
                kind="restore",
                ops=[{"version": version}],
                title=f"Back to v{version}",
                why=why,
                chat_id=self.chat_id,
                frozen=self.frozen,
            )
            self._finish(s, row.id)
            old = self._replace_open(s, row)
        self._announce(old)
        return self._proposed(row, True, [])

    def _check_complete(self, session: Session, row: Proposal) -> None:
        """Whether a finished proposal can go to the engineer as it is."""
        rows = edit_rows(row.draft_config, row.config)["agent"]
        if any(r["kind"] in ("step", "transition") for r in rows):
            if not row.seed_ids:
                raise Problem("Name at least one saved caller in `target_callers`. Use save_caller for a new one.")
            if not row.effect:
                raise Problem("Say in `aim` what callers get when it works.")
        found = checks.free(row.base_config, row.config, row.rule_ids)
        if found["graph"] == "failed" and self.refused < MAX_REFUSED:
            raise _NotShown("".join(f"\n- {r['text']}" for r in found["reasons"]))

    def _replace_open(self, session: Session, row: Proposal) -> list[str]:
        """One proposal per chat waits for the engineer. Also the one the message is about, wherever it was made."""
        rows = proposals.list_for(session, self.agent_id, chat_id=self.chat_id) if self.chat_id else []
        ids = [p.id for p in rows if p.state in proposals.OPEN]
        if self.about and self.about not in ids and proposals.get(session, self.about).state in proposals.OPEN:
            ids.append(self.about)
        old = [i for i in ids if i != row.id]
        for one in old:
            proposals.replace(session, one, row.id)
        return old

    def _announce(self, replaced: list[str]) -> None:
        for one in replaced:
            if not gate.stop(one):
                gate.announce(one)

    async def propose_rules(
        self, title: str, effect: str, trade_off: str, ops: list[RuleOp], evidence: list[Evidence]
    ) -> ToolResult:
        """Propose adding, changing or removing rules, each tied to the guideline line it comes from. `effect`: what will
        be checked from now on. `trade_off`: what it does not cover, or what it will also flag. Under 20 words each. The
        engineer sees the rule's `text` first."""
        return self._propose(
            "rules", ops, title=title, effect=effect, trade_off=trade_off, evidence=self._evidence(evidence)
        )

    async def propose_guidelines(self, title: str, effect: str, trade_off: str, ops: list[GuidelineOp]) -> ToolResult:
        """Propose adding, changing or removing guideline lines."""
        return self._propose("guidelines", ops, title=title, effect=effect, trade_off=trade_off)

    async def propose_change(
        self,
        title: str,
        effect: str,
        trade_off: str,
        ops: list[GraphOp],
        target_callers: list[str],
        target_rules: list[str],
        evidence: list[Evidence],
        why: str = "",
        depends_on: Optional[str] = None,
        replaces: Optional[str] = None,
        continue_proposal: Optional[str] = None,
        finished: bool = True,
    ) -> ToolResult:
        """Propose a change to the graph. `title`: what it does. `effect`: one short sentence, what changes for callers.
        `trade_off`: under 20 words, who pays for it and how; never empty. `why`: one sentence for the version history, the
        problem with its number: "Confirmed moves left the old appointment booked in 3 of 18 calls."

        `target_callers`: ids of the callers this is about; the engineer can have them call before and after. `target_rules`:
        ids of the rules it is meant to enforce. `depends_on`: the rule proposal it was made for. `replaces`: your own
        earlier proposal in this chat that this one makes unnecessary.

        Lint and the graph check run at once and you get their result. If they fail, fix it with a new proposal that
        `replaces` this one.

        For a big change, send a first part with `finished` false, then the next parts with `continue_proposal` set to
        its id and only the new ops, and `finished` true with the last."""
        if continue_proposal:
            return self._continue(continue_proposal, ops, finished)
        if finished and not target_callers:
            raise Problem("Name at least one saved caller as a target. Use save_caller for a new one.")
        return self._propose(
            "graph",
            ops,
            finished=finished,
            replaces=replaces,
            title=title,
            effect=effect,
            trade_off=trade_off,
            why=why,
            seed_ids=target_callers,
            rule_ids=target_rules,
            depends_on=depends_on,
            evidence=self._evidence(evidence),
        )

    async def build_agent(
        self,
        ops: list[AnyOp],
        title: str = "",
        effect: str = "",
        trade_off: str = "",
        continue_proposal: Optional[str] = None,
        target_callers: Optional[list[str]] = None,
        finished: bool = False,
    ) -> ToolResult:
        """Build the first draft of an agent that has no steps yet: guideline lines, persona, steps, transitions and
        rules, all on one card that grows while you work. The engineer watches it appear.

        The first call needs `title`, `effect` and `trade_off` (one short sentence each) and gives you the proposal's id.
        Send the next parts with `continue_proposal`. Add guideline lines first, with ids you choose, such as gl_verify:
        everything else names the lines it comes from in `from_lines`. Add steps before the transitions between them.
        Say `finished` with the last part, once callers are written down and named in `target_callers`. Give `effect` and
        `trade_off` again then, as they are true for the finished draft."""
        if continue_proposal is None:
            if not title:
                raise Problem("Give the first part a title.")
            return self._propose(
                "build", ops, finished=False, title=title, effect=effect, trade_off=trade_off, seed_ids=target_callers
            )
        with session_scope() as s:
            row = self._mine(s, continue_proposal)
            for name, text in (("title", title), ("effect", effect), ("trade_off", trade_off)):
                if text:
                    setattr(row, name, text)
            if target_callers:
                for seed_id in target_callers:
                    self._seed(s, seed_id)
                row.seed_ids = target_callers
            if finished and not row.seed_ids:
                raise Problem("Name the saved callers it has to pass in `target_callers`.")
        return self._continue(continue_proposal, ops, finished)

    async def draft_rules_apart(self, in_proposal: str) -> ToolResult:
        """Have the rules drafted by a second reader who sees only the guideline lines of that proposal, not your graph
        and not this chat. Call it once the graph stands. Then tie each rule to your steps, check it with `check_rule`,
        and where the graph breaks it find out which of the two readings is wrong."""
        config = self._agent(in_proposal)
        if not config.guidelines or not config.nodes:
            raise Problem("Add the guideline lines and the graph to the proposal first.")
        if self.ask is None:
            raise Problem("No second reader is available.")
        ideas, usage = await self.ask(rule_ideas.INSTRUCTIONS, rule_ideas.prompt(config), rule_ideas.RuleIdeas)
        self.asked.append(usage)
        n = len(ideas.rules)
        summary = f"{n} rule{'' if n == 1 else 's'} drafted" + (
            f", {len(ideas.unclear)} lines unclear" if ideas.unclear else ""
        )
        return ToolResult(ideas.model_dump_json(indent=1), summary, {"proposal_id": in_proposal})

    def _propose(
        self, kind: str, ops: list, *, finished: bool = True, replaces: Optional[str] = None, **fields: Any
    ) -> ToolResult:
        with session_scope() as s:
            old = [self._mine(s, replaces).id] if replaces else self._answered(s, kind)
            row = proposals.create(
                s, self.agent_id, kind=kind, ops=ops, chat_id=self.chat_id, frozen=self.frozen, **fields
            )
            if finished:
                self._finish(s, row.id)
            for one in old:
                proposals.replace(s, one, row.id)
            tied = [p.id for p in proposals.tie(s, row)] if finished else []
        self._announce(old)
        return self._proposed(row, finished, tied)

    def _answered(self, session: Session, kind: str) -> list[str]:
        """What a new proposal of this kind takes the place of: the one the message is about, or the rule change that
        one was made with. Once: a second new proposal of the kind stands beside the first."""
        if self.about is None:
            return []
        about = proposals.get(session, self.about)
        asked = [about] + ([proposals.get(session, about.depends_on)] if about.depends_on else [])
        return [p.id for p in asked if p.kind == kind and p.state in proposals.OPEN]

    def _finish(self, session: Session, proposal_id: str) -> None:
        row = proposals.finish(session, proposal_id)
        if self.about is not None:  # what the user had changed since, and this changes all the same
            since = touched(proposals.get(session, self.about).draft_config, self.frozen.config)
            mine = touched(row.base_config, row.config)
            row.changes_your_edits = meet(since, mine, "This changes {what}, which you just edited.")

    def _continue(self, proposal_id: str, ops: list, finished: bool) -> ToolResult:
        with session_scope() as s:
            self._mine(s, proposal_id)
            row = proposals.extend(s, proposal_id, ops)
            if finished:
                self._finish(s, proposal_id)
            tied = [p.id for p in proposals.tie(s, row)] if finished else []
        return self._proposed(row, finished, tied)

    def _proposed(self, row: Proposal, finished: bool, tied: list[str]) -> ToolResult:
        shown = gate.announce(row.id)
        for one in tied:
            gate.announce(one)
        text = f"Proposal {row.id}: {row.title}\n" + "\n".join(f"- {line}" for line in row.op_lines)
        if not finished:
            text += f"\nNot finished. Go on with continue_proposal {row.id}."
        elif shown["gate"]["graph"] == "passed":
            text += "\nLint and the graph check passed. The engineer decides about test calls and applying."
        else:
            text += "\nLint or the graph check FAILED:" + "".join(f"\n- {r['text']}" for r in shown["gate"]["reasons"])
        if shown["broken_callers"]:
            names = ", ".join(f"'{c['name']}'" for c in shown["broken_callers"])
            text += f"\nSaved callers who expect to end in a step this removes: {names}. Tell the engineer."
        return ToolResult(text, row.title, {"proposal_id": row.id})

    # ---- helpers ---------------------------------------------------------------------------

    def _agent(self, proposal_id: Optional[str]) -> AgentConfig:
        """The draft, or what a proposal makes of it."""
        if proposal_id is None:
            return self._draft()
        with session_scope() as s:
            row = proposals.get(s, proposal_id)
            if row.agent_id != self.agent_id:
                raise Problem(f"{proposal_id} is not a proposal for this agent.")
            return AgentConfig.from_dict(row.config)

    def _draft(self) -> AgentConfig:
        return AgentConfig.from_dict(self.frozen.config)

    def _with_rules(self, session: Session, rules: Optional[list[Rule]], rules_from: Optional[str]) -> AgentConfig:
        config = self._draft()
        if rules_from:
            row = proposals.get(session, rules_from)
            if row.agent_id != self.agent_id or row.kind == "restore":
                raise Problem(f"{rules_from} is not a change to this agent.")
            config = AgentConfig.from_dict(proposals.with_ops_of(row, self.frozen))
        if rules:
            ideas = [r.model_copy(update={"id": r.id or f"idea_{i + 1}"}) for i, r in enumerate(rules)]
            config.guidelines.append(Guideline(id="ideas", text="Rules that are only an idea", checks=ideas))
        return config

    def _call(self, session: Session, ref: str) -> Call:
        for call_id in (ref, f"{self.agent_id}-{ref.zfill(3)}"):
            call = session.get(Call, call_id)
            if call is not None and call.agent_id == self.agent_id:
                return call
        raise Problem(f"This agent has no call '{ref}'.")

    def _seed(self, session: Session, seed_id: str) -> SeedSpec:
        try:
            seed = store.get_seed(session, seed_id)
        except store.NotFound:
            seed = None
        if seed is None or seed.agent_id != self.agent_id:
            known = ", ".join(x.id for x in store.list_seeds(session, self.agent_id))
            raise Problem(f"There is no saved caller '{seed_id}'. There are: {known or 'none'}.")
        return spec_of(seed)

    def _check_seed(self, session: Session, spec: SeedSpec, config: AgentConfig) -> None:
        ends = {n.id: n.name for n in config.nodes if n.end}
        ids = {name: i for i, name in ends.items()}
        spec.expect.end_steps = [ids.get(e, e) for e in spec.expect.end_steps]
        wrong = [i for i in spec.expect.end_steps if i not in ends]
        if wrong:
            listed = ", ".join(f"{i} ({name})" for i, name in ends.items())
            raise Problem(f"{', '.join(wrong)} is not the id of an end step. They are: {listed}.")

    def _mine(self, session: Session, proposal_id: str) -> Proposal:
        row = proposals.get(session, proposal_id)
        if row.agent_id != self.agent_id or row.chat_id != self.chat_id:
            raise Problem(f"{proposal_id} is not a proposal from this chat.")
        return row

    def _evidence(self, evidence: list[Evidence]) -> list[dict]:
        with session_scope() as s:
            return [{**e.model_dump(), "call_id": self._call(s, e.call_id).id} for e in evidence]

    def simulation_cost(self) -> Optional[float]:
        return costs.add(*self.simulation_costs)


def _guarded(tool: Tool, ids: dict[tuple, str]) -> Tool:
    """Mistakes the model can correct come back as text, not as exceptions."""

    @functools.wraps(tool)
    async def call(*args: Any, **kwargs: Any) -> ToolResult:
        try:
            with same_ids(ids):
                return await tool(*args, **kwargs)
        except (Problem, OpError, ValidationError, proposals.ProposalError, store.NotFound) as e:
            return ToolResult(f"Not done: {e}", str(e)[:160], ok=False)

    return call


# ---- edits and paths as text -------------------------------------------------------------------


def _edit_text(row: dict, config: Optional[AgentConfig]) -> str:
    """One row of edit_rows. With `config`, the agent after it, also what it said before and says now."""
    if "kind" not in row:  # a guideline line
        text = f"{row['change']} guideline {row['number']}: {row['after'] or row['before']}"
        if config and row["change"] == "changed" and row["before"] != row["after"]:
            text += f"\n  before: {row['before']}"
        return text + "".join(f"\n  {c['change']} rule: {c['text']}" for c in row["checks"])
    if row["kind"] == "setting":
        text = f"changed {row['label'].lower()}"
        return text + (f"\n  before: {row['before']}\n  after: {row['after']}" if config else "")
    text = f"{row['change']} {row['kind']} {row['name']}"
    if row.get("renamed_from"):
        text += f", renamed from {row['renamed_from']}"
    if row.get("was_to"):
        text += f", went to {row['was_to']['name']}, goes to {row['to']['name']}"
    if config is None:
        labels = ", ".join(f["label"].lower() for f in row["fields"])
        return text + (f" ({labels})" if labels else "")
    node = next((n for n in config.nodes if n.id == row["id"]), None)
    if row["change"] == "added" and node:
        return f"{text}\n{step_text(node)}"
    for f in row["fields"]:
        before, after = (
            x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in (f["before"], f["after"])
        )
        text += f"\n  {f['label']}, before: {before}\n  {f['label']}, after: {after}"
    return text


def _graph_line(found: Any) -> str:
    line = f"{found.status.replace('_', ' ')}. {found.reason}"
    if found.path:
        hops = [
            h["name"] if h["kind"] == "step" else f"[{h['name']} {'succeeds' if h['ok'] else 'fails'}]"
            for h in found.path
            if h["kind"] == "tool" or h["kind"] == "step"
        ]
        takes = [h["name"] for h in found.path if h["kind"] == "transition"]
        line += f" Shortest way: {' > '.join(hops)}, by taking {', '.join(takes) or 'nothing'}."
    return line


# ---- the tool line in the chat ---------------------------------------------------------------


def _only(args: dict[str, Any], name: str) -> dict[str, Any]:
    """The one object a tool takes. The harness may hand over its fields without the name around them."""
    inner = args.get(name)
    return inner if isinstance(inner, dict) else args


def title(tool: str, args: dict[str, Any]) -> str:
    """A plain sentence for a tool call, before it has a result."""
    if tool == "read_call":
        number = re.fullmatch(r"(?:.*-)?(\d{1,4})", str(args.get("call_id", "")))
        return f"Read call {number[1]}" if number else "Read a test call"
    if tool == "read_step":
        return f"Read the step {args.get('step', '')}"
    if tool == "read_skill":
        return f"Used the skill: {str(args.get('name', '')).replace('-', ' ').capitalize()}"
    if tool == "ask_subagents":
        return str(args.get("doing") or "Reading")
    if tool == "simulate":
        n = len(args.get("saved_callers") or []) + len(args.get("new_callers") or [])
        n *= args.get("runs") or 1
        return f"Tried {'the fix' if args.get('ops') else 'the draft'} in {n} call{'' if n == 1 else 's'}"
    if tool == "propose" and args.get("continue_proposal"):
        n = len(args.get("ops") or [])
        return f"Build on, {n} part{'' if n == 1 else 's'}"
    if tool == "propose_restore":
        return f"Propose going back to version {args.get('version', '')}".rstrip()
    if tool == "read_versions":
        return f"Read version {args['number']}" if args.get("number") else "Read the versions"
    if tool in ("propose", "propose_rules", "propose_guidelines", "propose_change"):
        return f"Propose: {args.get('title', '')}"
    if tool == "check_rule":
        text = _only(args, "rule").get("text")
        return f"Check the rule: {text}" if text else "Check a rule"
    if tool == "save_caller":
        return f"Save the caller: {_only(args, 'caller').get('name', '')}"
    if tool == "build_agent":
        n = len(args.get("ops") or [])
        parts = f"{n} part{'' if n == 1 else 's'}"
        return f"Build on, {parts}" if args.get("continue_proposal") else f"Start building: {args.get('title', '')}"
    return {
        "draft_rules_apart": "Have the rules drafted apart from the graph",
        "search_calls": "Search the calls",
        "read_notes": "Read the clinic's notes",
        "read_finding": "Read the finding",
        "read_numbers": f"Count the calls{' in ' + str(args['step']) if args.get('step') else ' step by step'}",
        "try_change": "Try a change",
    }.get(tool, tool)
