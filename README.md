# Agent Studio

Build, test and improve voice agents for healthcare phone calls, by hand or with a copilot.

An agent is a graph: each step says what to do, each transition says when to move on and what to collect. You edit the graph, talk to it in the browser, and see the path the call took. The Agent Copilot turns a clinic's notes into such an agent, finds the production calls that broke one of the clinic's guidelines, and proposes a change, which a person can have tested and applies.

What it is and why it is built this way: [solution.md](solution.md).

```
browser mic  ->  ElevenLabs STT  ->  OpenAI LLM + Pipecat Flows graph  ->  ElevenLabs TTS  ->  browser
```

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) (it fetches Python 3.11), Node 22, an OpenAI key and an ElevenLabs key.

```bash
cp backend/.env.example backend/.env    # then fill in the two keys
```

```bash
make install
```

```bash
make demo
```

Open <http://localhost:7860>. That is one server for both the backend and the built UI. It opens with three agents and 565 mock production calls.

Without keys you can look at everything, but calls and the copilot don't answer.

Something to try:

- Open **Clinic Scheduler**, choose **Test** on the right, then **Start call**, and ask to book an appointment. **Text** does the same without a microphone.
- **Calls** lists the mock production calls. **Findings** shows which of them broke a guideline, and the copilot can look into one.
- Move the pointer into the bottom right corner of the window: a flask button appears. It has the parts of the demo in order, and puts Clinic Scheduler back to its start.

Port taken? `make demo PORT=8000`. Start over with a fresh database: `make seed`.

## Develop

| Command | What it does |
| --- | --- |
| `make dev` | Both dev servers. The UI on <http://localhost:5175> reloads on a change; restart after a backend change. |
| `make check` | Lint, types, unit, API and browser tests. `make -j4 check` takes about two minutes. |
| `make sim` | An LLM plays the caller against the real agent, and code checks the call. Needs keys and costs a few cents. |
| `make seed` | Reset the database and seed it again. |

`make help` lists the rest. The browser tests need Playwright's browser once: `npx --prefix frontend playwright install chromium`.

## Layout

| Path | What is there |
| --- | --- |
| `backend/bot.py` | The voice pipeline (WebRTC, speech, LLM). It also mounts the HTTP API. |
| `backend/agent_builder/` | The agent document: schema, checks, graph search, diff, patch, and the compiler to Pipecat Flows. Pure code. |
| `backend/app/` | API routes, SQLite store, call recording, text calls, settings, seeding. |
| `backend/copilot/` | The copilot: its chats, tools and playbooks, the changes it proposes, their checks, and findings. |
| `backend/harness/` | Simulated calls: an LLM plays the caller, code judges the call. The copilot tests its changes with it. |
| `backend/mocks/` | The mock clinic and payer the tools talk to. |
| `backend/baselines/` | The three agents the app starts with. |
| `backend/tests/` | Unit and API tests. They need no network and no keys. |
| `frontend/src/` | The UI. `components/` are the panels, `store/` the state, `copilot/` the copilot's client, `commands.ts` what a user can do, `nav.ts` how surfaces open each other. |
| `frontend/e2e/` | Browser tests. |
| `data/call-sets/demo/` | The clinic scheduler's 165 mock calls and the three versions they ran on. |
| `data/synthetic-calls/` | The mock calls of the other two agents, and older ones the tests use. |
| `data/clinic-notes/`, `data/demo/` | Made-up notes to build an agent from, and a finished build of one. |

[AGENTS.md](AGENTS.md) says how to run, simulate and verify in more detail, for coding agents and people.
