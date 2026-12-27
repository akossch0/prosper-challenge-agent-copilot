# AGENTS.md

How to start, change and verify this repo. Run everything from the repo root.

## Layout

- `backend/`: one Python process.
  - `bot.py`: the Pipecat voice bot. Tuned against real audio that tests cannot check: move code out of it, do not rewrite it.
  - `agent_builder/`: the agent document, pure code. `validation.py` is a list of checks, `graph.py` the path search, `builder.py` the compiler to Pipecat Flows, `patch.py` and `diff.py` the edits, `rules/` the two checkers of guideline checks (on the graph, and on a call).
  - `app/`: `api/` (one route module per area), `store/` (one module per area, used as `store.<name>`), `settings.py` (every path, env var and model default), `text_session.py` (the text-call engine), `trace.py` (one call shape, live or stored), `recorder.py`, `launch.py`, `seed.py`.
  - `copilot/`: chats, tools, playbooks, proposals, their checks, and findings. Its `__init__.py` lists the files.
  - `harness/`: simulated calls. `scenarios.py` and `run.py` are the command line's, `seeds.py` the saved callers the copilot tests a change with.
  - `mocks/`, `baselines/`: the mock clinic and payer data, and the three seeded agents.
- `frontend/`: the UI (Vite, React, React Flow, zustand, Base UI, Dockview).
- `data/`: mock production calls, and clinic notes to build an agent from.

## Keys and settings

- `backend/.env` holds `OPENAI_API_KEY` and `ELEVENLABS_API_KEY`. Never print or commit it. `backend/.env.example` is the template and lists the optional settings.
- The project's `.env` wins over a key exported in your shell.

## Start

```bash
make install        # uv sync in backend/, npm ci in frontend/
make demo           # builds the UI and serves it from the backend on http://localhost:7860
make dev            # both dev servers; UI on http://localhost:5175 (reloads), API on 7860 (restart after a change)
make seed           # drop all tables and seed the three agents and their calls
```

- The first start makes and seeds the database, `backend/data/prosper.db`.
- There are no migrations. `SCHEMA_VERSION` in `app/db.py` is stamped into the file; a database of another version is refused with a pointer to `make seed`. Raise it with any table change `create_all` cannot make (it adds tables, never columns).
- A scratch database beside a running app: `PROSPER_DB=/tmp/s.db uv run --directory backend python bot.py --port 7871` and `PROSPER_BACKEND=http://localhost:7871 npm --prefix frontend run dev`.
- What was planted in a mock call goes to the `calltruth` table, which no API route serves and the copilot must never read (`tests/test_copilot_labels.py`, `tests/test_labels_unreachable.py`).

## Rules of the code

- `requires` on a transition: the runtime refuses it until those tools have succeeded in the step.
- Guidelines and their checks are part of the agent document. The graph check says `enforced`, never "safe".
- Drafts have a `revision`. Send `base_revision` with every draft write; a stale one is refused with 409.
- The copilot proposes, a person applies. No tool in `copilot/tools.py` applies anything, and tests check that.
- The graph check runs by itself on the current draft. Simulated calls start only on a command.
- Apply works whatever the checks say, except on a clash. `accept` names what the person saw had failed or was skipped, and the version record keeps it.
- A playbook is a markdown file in `backend/copilot/skills/`. Adding one is enough. The copilot's models are in `backend/copilot/models.json`.
- Frontend: only `nav.ts` sets the route. Components read their props and the store. `styles.css` is one file whose order matters: use the tokens at the top, never a literal colour, radius or font size.

## Simulate

A simulated call runs the real compiler, the Pipecat Flows `FlowManager`, the OpenAI LLM and the mock tools without audio. A second LLM plays the caller. Each costs a few cents.

```bash
uv run --directory backend python -m harness list         # scenarios (backend/harness/personas/)
make sim SCENARIO=reminder_confirm                        # one; without SCENARIO, all of them
uv run --directory backend python -m harness voice-smoke --agent clinic_scheduler   # one real WebRTC call against a running backend
```

The copilot without the UI, on a scratch database:

```bash
PROSPER_DB=/tmp/copilot.db uv run --directory backend python -m copilot ask "Look at call 111 and fix what went wrong."
```

Reports go to `backend/evidence/` (gitignored).

## Verify

```bash
make -j4 check      # all of the below, about 2 minutes
make lint           # ruff (make fmt fixes)
make test           # pytest, no network
make test-ui        # Vitest on the pure frontend modules
make e2e            # Playwright: the key states, keys, undo, deletes, navigation, the copilot on recorded answers
```

- `backend/tests/golden/api_shapes.json` pins every response the UI reads. After an intended change: `UPDATE_GOLDEN=1 uv run --directory backend pytest tests/test_api_shapes.py`.
- The browser tests can also compare screenshots. `make e2e-update` takes them; from then on `make e2e` compares exactly, on the same machine.
- Tests seed with `PROSPER_CALLS=old`: the clinic scheduler's one version and its 200 older calls in `data/synthetic-calls/`.
