# Agent Studio

Agent Studio is a single workspace for building healthcare voice agents, testing them, and improving them from production calls and customer feedback. Users can edit the conversation graph and instructions directly, or let the copilot modify the same agent from natural language input.

Every voice agent starts with the same building blocks: a voice and text call runtime, static graph checks, simulated test callers, recorded call traces, and version history. Every clinic handles calls differently, so the studio starts without rules of its own. As the person deploying the agent (an FDE or AI PM, from here on FDE) adds guidelines, test callers, and detectors, the studio encodes how a specific workflow is shaped at that clinic.

The design targets the two responsibilities that take a significant amount of the deployment team's time today: turning messy clinic notes into a working first agent, and diagnosing and fixing failures once calls hit production.

![The loop: clinic notes, create, guide, calls, find, fix, verify, approve, and back to calls as a new version](docs/diagrams/loop.excalidraw.png)

## Create

As the challenge has also defined, an agent is a directed graph. Each step specifies what the agent says and does at that point in the call, and each transition specifies when to move on and which fields to collect along the way. It is possible to build and edit the graph by hand on the UI, tweak a single line in a prompt, and test the agent from the browser over voice or text.

To start faster, users can give the copilot raw clinic material: pasted emails, chat threads, meeting transcripts, or a plain natural language description. When an important detail is missing or ambiguous, the copilot asks before guessing. It then drafts the full voice agent, including its guidelines, graph steps, settings, and starter test callers, and puts the result on the canvas for users to review as one proposal.

Everything lives in a single JSON document that compiles into a Pipecat Flows graph when a call starts. As the graph is edited, structural validation runs continuously to verify that a start step exists, every step is reachable, every step either transitions onward or ends the call, and no loop traps a caller without a way out.

## Guide

A guideline is a plain sentence stating one rule for how the agent should behave, written so the clinic can read and sign off on it. For example: when a patient reschedules an appointment, never cancel the old slot before the new one is booked.

Many clinic rules are constraints on order, repetition, or reachability. The copilot translates those guidelines into five deterministic rule types that code can evaluate directly:

- **Before:** the new slot is booked before the old one is cancelled.
- **Never after:** once the call is handed to the front desk, nothing more is booked.
- **At most:** a patient lookup runs at most twice.
- **Leads to:** a booking is always followed by a confirmation before the call ends.
- **Always reachable:** every step still has a way to the confirmation step.

Subjective rules like "never give medical advice" stay as plain-text guidelines without a code check.

![One guideline becomes one check, which runs on the graph and on the calls](docs/diagrams/guideline.excalidraw.png)

Each check runs in two places. On the graph, a breadth-first search explores every path the runtime permits and returns the shortest counterexample if any route can break the rule. On recorded calls, the same check walks the call trace (steps, transitions, tool calls, and their results) to flag calls that broke it.

## Find

In production, a clinic may flag a single bad call. The FDE still has to figure out what went wrong and how many other callers hit the same bug. In Agent Studio, any guideline violated by recorded calls surfaces as a finding with the full list of affected calls attached.

Clicking **Investigate** hands that finding to the copilot. It inspects the failing call traces and the relevant graph steps, identifies the root cause, and drafts a fix. Typing a clinic's complaint straight into the copilot chat kicks off the same investigation.

Findings is built to host multiple call detectors. Each detector is effectively a function of the calls and the agent graph, with one implemented today: the deterministic guideline checks running across stored calls. This leaves detectors open for any LLM-based logic in the future. For guidelines that cannot be expressed as a code check in a simple way, users can ask the copilot to read a sample of calls and evaluate their transcripts, which is a first step toward LLM-based detectors.

## Fix

The copilot never mutates the agent on its own. Instead, it proposes a change and previews the edited steps directly on the graph. The proposal card in chat summarizes what changes, why, any risks or trade-offs, and whether every checked guideline still holds. From there, the FDE applies the proposal, asks for adjustments, or discards it.

Under the hood, a proposal is a list of small, targeted edit operations compiled to JSON Patch over the agent document, referencing steps and transitions by stable ID. Unrelated edits made in the meantime don't affect it. If both changed the same field of a step, the conflict is caught and the proposal has to be regenerated.

Every applied change becomes a saved version recording what changed and why, alongside manual edits, so users can roll back to any prior version at any time. Once a fix for a finding is applied, the finding moves into a watching state. It resolves automatically once the check has passed on a reasonable number of new calls; if the problem recurs, the finding reopens.

## Verify

The idea behind the copilot is a verification loop. Like a coding agent, it should be able to test its own work and correct it, so I gave it three tools for that: structural checks on the graph, guideline checks, and simulated phone calls. This way, a proposal has already been through a few rounds of checking by the time a user sees it. It's the same idea as automated code review: rudimentary issues are fixed before a person looks, which saves time and back and forth.

For a bug fix, the copilot writes a targeted test caller: a simulated patient with a persona, a reason for calling, and an expected outcome. It can run that caller against the proposed change before showing users the fix and inspect the resulting transcript. When users want higher confidence before applying and assess regression on top of the applied fix, it's possible to launch a comparison run where saved callers talk to both the current agent and the proposed version side by side, showing whether the bug is fixed and whether anything else regressed. Naturally, this cannot stand in place of complete production evaluation suites, but it can grow into one. It certainly gives the copilot and the user a sense of the impact of the change.

Applying a change saves its new test callers onto the agent (users can also create more on demand), so each production incident permanently expands the agent's regression and evaluation suite.

Each simulation runs a second LLM as the caller against the same compiled graph and mock tools used in real calls. Deterministic checks evaluate the call trace first, then a subagent reviews the transcript without being told anything changed (with a second one confirming serious issues). The copilot wrote the change, so it is inherently biased towards its own solution. It can also launch subagents of its own, for example to read many calls in parallel.

## Key decisions

**1. An open harness over a fixed pipeline.** I could have built the copilot as a workflow with fixed stages: read the notes, draft the graph, test it, fix it. Instead it is one agent in a loop, with tools and written playbooks. A stronger model can then skip or combine steps without me rebuilding the workflow, and a new ability is a new tool or a text file. The trade-off is predictability: the same request can take a different route each time, which makes the copilot harder to test than a pipeline.

**2. Turn a clinic's knowledge into checks.** What makes an agent right for one clinic is mostly knowledge in people's heads, emails, or institutional documents. The studio gives it a place: the FDE pastes in the sources with some instructions, and the copilot turns them into a list of guidelines, with a check wherever it can. The clinic can read it, code can evaluate it, and every later change is checked against it, whoever makes it. The studio ships without clinic rules, so it can be shaped to different clinics and types of agents. The trade-off is that the supported check types are limited in expressiveness. There are five simple types, so each one gives a definite answer and is easy to review, but not every guideline can become one. Detectors on the other hand are the open counterpart: they only point at calls worth looking into, so they could use any arbitrary logic, including LLM-based ones.

**3. Give the copilot a way to check its own work.** A model that writes a change and stops there leaves the user to find its mistakes. With a verification loop, the copilot gets feedback on each attempt and can correct it first. The feedback comes from code wherever possible, because that is fast, free, and gives the same answer every time. For what code can't see, test callers phone the changed agent and a subagent reviews the calls. The trade-off is cost against fidelity: calls to the real compiled agent show the most, but take minutes and cost money, so the copilot makes only a few and larger runs are up to the FDE.

**4. The copilot proposes, a person decides.** The copilot never changes the agent itself. It opens something like a change request, a few targeted edits that the FDE can review, adjust, apply, or discard. Checks inform that decision and don't block it, and the saved version records whether tests were run or skipped. This works because the whole agent is one JSON document, so every change can be compared and rolled back. The trade-off is iteration speed compared to an autonomous copilot, and one user at a time working on the agent. However, for healthcare calls in production, I think giving proper visibility into changes and enforcing human review is still important.

## Assumptions

- **Integrations already exist.** Clinic systems are wired up and described as tools. The copilot decides where to call a tool, not how to build one.
- **Tool results are truthful.** When a tool reports that an appointment was booked or cancelled, that change happened.
- **Call handover lives in the phone system.** When the agent routes a caller to the front desk, the clinic's telephony layer handles the transfer.
- **The model provider is cleared to process patient data.**
- **Production calls include structured traces.** Each call arrives with its step history, tool calls and results, and the agent version it ran on.
- **Text simulations are representative enough to test flow changes.** Test callers type rather than speak, so audio issues like accents, background noise, and interruptions are not covered.
- **Single-editor workflow.** Only one person edits a given agent at a time.

## What was built, mocked, and left out

![Architecture: what the starter code provided, what I extended, what is new, and what is mocked](docs/diagrams/architecture.excalidraw.png)

**Built**

- The visual graph editor with undo/redo, version history and restore, live structural validation, and browser test calls by voice and text.
- The copilot harness: drafting an agent from unstructured notes, investigating findings or complaints, proposing targeted agent edits, and trying them out with test callers. Any edit that can be made by hand can also be made via the copilot.
- Guidelines compiled into deterministic checks, findings with post-fix watching, and reusable test callers.
- Extensions to the starter Pipecat Flows pipeline: global transitions available from every step, tools that are only available in the steps that need them, and transition guards that refuse to advance until required tools have succeeded.

**Mocked**

- **Production call history.** All stored calls are synthetic. For the clinic scheduler (165 calls across three versions), a simulated caller talked to the real compiled agent.
- **Clinic and payer backends.** Patients, appointments, claims, and the six tools operating on them run against local mock data.

**Left out**

- **Sources other than text.** Notes come in as pasted text. Documents, images, call recordings, or a direct connection to email and chat would all feed the same copilot, so they add integration work without changing the idea.
- **A full evaluation suite for the copilot.** I tried it on a handful of realistic problems. Measuring how often it finds the right fix would take many more, ideally from real deployments, and would show whether a new model or playbook helps.
- **Real production data.** Calls would come from the phone platform and clinic systems. Without seeing their format, any import would be guesswork.
- **What a deployed product needs around it.** Telephony, authentication, patient data protection, gradual rollout of new versions, and several users working on one agent matter in production, but they don't help to prove the copilot workflow.
- **Anything that runs by itself.** Checks and test calls start with a click. Running them on a schedule or on every new call makes sense once real calls arrive.

## Future extensions

**Continuous detection.** Run detectors automatically as production calls arrive, so findings are queued before a clinic reports a problem.

**Clinic-specific model detectors.** Extend Findings beyond trace rules to LLM-based detectors that read transcripts:

- **Caller frustration:** flag calls where sentiment drops and pinpoint the step where it turned.
- **Missed urgency:** catch callers who mention symptoms like chest pain in passing while the agent keeps booking routine slots, with thresholds tuned per clinic.
- **Unmet requests:** surface recurring requests the agent cannot handle yet (such as prescription refills) to guide what to build next.

An FDE would define a new detector in a single sentence, the same way guidelines work today. Detectors that prove valuable across several clinics graduate into the base studio so every new deployment benefits from earlier ones.

**KPIs the copilot can optimize for.** Guidelines say what must never happen, but not what good looks like. From a clinic's notes and calls, the copilot would propose a few KPIs, such as the share of callers who get booked without a handover, and the FDE would confirm them. A separate page would chart each one over time and across versions against its target.

KPIs also give the copilot something to climb. It could try many small changes against test callers, keep those that raise the score, and drop any that break a guideline or fail one of them. The FDE would still apply the winner, and production calls would show whether the KPI really moved.
