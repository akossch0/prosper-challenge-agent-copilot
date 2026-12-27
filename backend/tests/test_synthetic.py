import json
import shutil

from sqlmodel import func, select

from app import store
from app.db import reset_db, session_scope
from app.models import Call, CallTruth, Event, Turn
from app.seed import seed_baselines
from app.synthetic import SYNTHETIC_DIR, import_synthetic_calls, synthetic_files


def _sample(tmp_path, n=2):
    for baseline in ("clinic_scheduler", "claim_status_caller", "appointment_reminder"):
        (tmp_path / baseline).mkdir(parents=True)
        for p in sorted((SYNTHETIC_DIR / baseline).glob("*.json"))[:n]:
            shutil.copy(p, tmp_path / baseline / p.name)
    return tmp_path


def test_import_maps_calls_and_hides_truth(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    root = _sample(tmp_path / "calls")
    reset_db()
    with session_scope() as s:
        seed_baselines(s)
        assert import_synthetic_calls(s, root) == 6
        assert import_synthetic_calls(s, root) == 0  # idempotent
    with session_scope() as s:
        assert s.exec(select(func.count()).select_from(CallTruth)).one() == 6
        doc = json.loads(synthetic_files(root)[0].read_text())
        call = s.get(Call, doc["call"]["id"])
        assert call.source == "mock_production" and call.version_number == 1
        assert call.meta["mode"] == "voice"
        assert s.exec(select(func.count()).select_from(Turn).where(Turn.call_id == call.id)).one() == len(doc["turns"])
        transitions = s.exec(select(Event).where(Event.call_id == call.id, Event.type == "transition")).all()
        assert transitions and all(e.data.get("transition_id") for e in transitions)
        detail = store.call_detail(s, call.id)
        assert "truth" not in json.dumps(detail, default=str)
        listed = store.list_calls(s, call.agent_id)
        assert all(row["scenario_id"] is None for row in listed)  # a persona line is not a scenario
        assert "truth" not in json.dumps(listed, default=str)
        store.delete_agent(s, call.agent_id)
    with session_scope() as s:
        assert s.get(CallTruth, doc["call"]["id"]) is None


def test_every_file_targets_a_baseline():
    files = synthetic_files()
    assert len(files) == 600


def test_stale_baselines_are_detected(tmp_db):
    from app.models import AgentVersion
    from app.seed import stale_baselines

    reset_db()
    with session_scope() as s:
        seed_baselines(s)
    with session_scope() as s:
        assert stale_baselines(s) == []
        v1 = s.exec(select(AgentVersion).where(AgentVersion.agent_id == "appointment_reminder")).one()
        v1.config = {**v1.config, "persona": "Always call one of the available functions."}
        s.add(v1)
    with session_scope() as s:
        assert stale_baselines(s) == ["appointment_reminder"]


def _stream_ok(s, call_id, n_turns):
    events = s.exec(select(Event).where(Event.call_id == call_id).order_by(Event.seq)).all()
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    turns = [e for e in events if e.type == "turn"]
    assert len(turns) == n_turns
    assert [e.data["turn_seq"] for e in turns] == list(range(1, n_turns + 1))
    assert all(set(e.data) == {"turn_seq", "role", "text"} and e.data["text"] for e in turns)
    # Interleaved by time, not appended: some other event sits between the first and last line.
    first, last = events.index(turns[0]), events.index(turns[-1])
    assert any(e.type != "turn" for e in events[first:last])
    assert [e.at for e in events] == sorted(e.at for e in events)


def test_imported_calls_have_turn_events_in_time_order(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("PROSPER_SYNTHETIC", "1")
    root = _sample(tmp_path / "calls", n=1)
    reset_db()
    with session_scope() as s:
        seed_baselines(s)
        import_synthetic_calls(s, root)
    with session_scope() as s:
        for path in synthetic_files(root):
            doc = json.loads(path.read_text())
            _stream_ok(s, doc["call"]["id"], len(doc["turns"]))
