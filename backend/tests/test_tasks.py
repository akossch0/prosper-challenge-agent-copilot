"""The registry of background tasks and live calls, and the schema stamp."""

import asyncio
from types import SimpleNamespace

import pytest

from app import db, settings, tasks


async def test_spawned_tasks_are_kept_until_they_finish():
    gate = asyncio.Event()
    task = tasks.spawn(gate.wait(), name="t", kind="batch")
    assert tasks.running("batch") == [task] and tasks.running("other") == []
    gate.set()
    await task
    await asyncio.sleep(0)
    assert tasks.running("batch") == []


async def test_a_voice_call_holds_its_agent_while_it_runs(monkeypatch):
    import bot

    seen = []
    recorder = SimpleNamespace(agent_id="a", call_id="c1")

    async def transport(*_args):
        return None

    async def run_bot(*_args):
        seen.extend((h.kind, h.call_id) for h in tasks.holds_on("a"))
        raise RuntimeError("the call broke")

    monkeypatch.setattr(bot, "create_transport", transport)
    monkeypatch.setattr(bot, "prepare_call", lambda *a, **k: SimpleNamespace(recorder=recorder))
    monkeypatch.setattr(bot, "run_bot", run_bot)
    with pytest.raises(RuntimeError):
        await bot.bot(SimpleNamespace(body={"agent_id": "a"}))
    assert seen == [("voice", "c1")]
    assert tasks.holds_on("a") == []


def _version(engine):
    with engine.connect() as conn:
        return conn.exec_driver_sql("PRAGMA user_version").scalar()


def _set_version(n):
    with db.get_engine().begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version = {n}")


def test_a_new_database_is_stamped(tmp_db):
    db.init_db()
    assert _version(db.get_engine()) == db.SCHEMA_VERSION


def test_a_database_from_before_the_stamp_is_schema_1(tmp_db, monkeypatch):
    db.init_db()
    _set_version(0)
    monkeypatch.setattr(db, "SCHEMA_VERSION", 1)
    db.init_db()
    assert _version(db.get_engine()) == 1
    _set_version(0)
    monkeypatch.setattr(db, "SCHEMA_VERSION", 2)
    with pytest.raises(db.SchemaMismatch):
        db.init_db()


def test_another_schema_is_refused_until_it_is_reset(tmp_db):
    db.init_db()
    _set_version(99)
    with db.get_engine().begin() as conn:
        conn.exec_driver_sql("CREATE TABLE from_another_version (id INTEGER)")
    with pytest.raises(db.SchemaMismatch, match="make seed") as e:
        db.init_db()
    assert str(settings.db_path()) in str(e.value)
    db.reset_db()
    assert _version(db.get_engine()) == db.SCHEMA_VERSION
    assert "from_another_version" not in db._tables(db.get_engine()).tables
    db.init_db()
