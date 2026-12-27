#
# Reset and seed: the three baselines become agents with a draft and version 1 each. The clinic
# scheduler gets the versions and calls of a call set instead (data/call-sets/, settings.call_set()).
# Agent ids are the baseline file stems (clinic_scheduler, claim_status_caller,
# appointment_reminder), so the harness and docs can refer to them stably.
# The scenario files (harness/personas/*.json) become their scenarios,
# scenario id = file stem. The mock dataset itself is code (mocks/dataset.py).
# The synthetic production calls in data/synthetic-calls/ are imported as mock_production
# calls on version 1 (app/synthetic.py); their hidden truth goes to CallTruth.
#
#   python -m app.seed            # drop all tables, recreate, seed
#

from __future__ import annotations

import json

from sqlmodel import Session, func, select

from harness import seeds
from harness.scenarios import load_files

from . import store
from .db import init_db, reset_db, session_scope
from .models import Agent, Call, Scenario
from .seed_calls import import_seed_calls
from .settings import BASELINES_DIR, call_set, db_path
from .synthetic import create_set_agent, import_synthetic_calls, set_agent

BASELINE_IDS = ("clinic_scheduler", "claim_status_caller", "appointment_reminder")


def baseline_configs() -> dict[str, dict]:
    return {stem: json.loads((BASELINES_DIR / f"{stem}.json").read_text()) for stem in BASELINE_IDS}


def seed_baselines(session: Session) -> list[str]:
    """Insert each baseline as an agent with a draft, version 1 and its seeds. Returns the agent ids."""
    for stem in BASELINE_IDS:
        _seed_baseline(session, stem)
    return list(BASELINE_IDS)


def _seed_baseline(session: Session, stem: str) -> None:
    chosen = call_set()
    if chosen and set_agent(chosen) == stem:
        create_set_agent(session, chosen)
    else:
        store.create_agent(session, baseline_configs()[stem], agent_id=stem)
        store.create_version(session, stem)
    for seed_id, spec in seeds.load_file(stem).items():
        store.create_seed(session, stem, spec.model_dump(), created_by="seed", seed_id=seed_id)
    import_seed_calls(session, stem)


def seed_agent(session: Session, stem: str) -> None:
    """One baseline agent with everything it is seeded with, its scenarios and production calls included."""
    _seed_baseline(session, stem)
    seed_scenarios(session)
    import_synthetic_calls(session)


def seed_scenarios(session: Session) -> list[str]:
    """Insert every scenario file whose agent exists. Returns the scenario ids."""
    ids = []
    for scenario in load_files():
        spec = scenario.model_dump(exclude_unset=True)
        if session.get(Agent, spec["agent"]) is None or session.get(Scenario, spec["id"]) is not None:
            continue
        meta = dict(spec.get("meta") or {})
        if spec.get("description"):
            meta["description"] = spec["description"]
        store.create_scenario(session, spec["agent"], {**spec, "meta": meta}, scenario_id=spec["id"])
        ids.append(spec["id"])
    return ids


def stale_baselines(session: Session) -> list[str]:
    """Baseline agents whose seeded version 1 no longer matches backend/baselines/<id>.json
    (the files changed after this database was seeded)."""
    stale = []
    for stem, config in baseline_configs().items():
        if session.get(Agent, stem) is None or (call_set() and set_agent(call_set()) == stem):
            continue
        try:
            v1 = store.get_version(session, stem, 1)
        except store.NotFound:
            continue
        if store.canonical(v1.config) != store.canonical(config):
            stale.append(stem)
    return stale


def is_empty(session: Session) -> bool:
    return session.exec(select(func.count()).select_from(Agent)).one() == 0


def ensure_seeded() -> bool:
    """Create missing tables; seed the baselines if there are no agents, and the scenarios
    if there are none. Returns True if anything was seeded."""
    init_db()
    with session_scope() as s:
        seeded = False
        if is_empty(s):
            seed_baselines(s)
            seeded = True
        if s.exec(select(func.count()).select_from(Scenario)).one() == 0:
            seeded = bool(seed_scenarios(s)) or seeded
        if s.exec(select(func.count()).select_from(Call).where(Call.source == "mock_production")).one() == 0:
            seeded = bool(import_synthetic_calls(s)) or seeded
        return seeded


def reset_and_seed() -> list[str]:
    """Drop every table, recreate and seed. Returns the seeded agent ids."""
    reset_db()
    with session_scope() as s:
        ids = seed_baselines(s)
        seed_scenarios(s)
        import_synthetic_calls(s)
        return ids


def main() -> None:
    ids = reset_and_seed()
    with session_scope() as s:
        calls = s.exec(select(func.count()).select_from(Call).where(Call.source == "mock_production")).one()
    print(
        f"Reset {db_path()} and seeded {len(ids)} agents ({', '.join(ids)}), their scenarios "
        f"and {calls} mock production calls"
    )


if __name__ == "__main__":
    main()
