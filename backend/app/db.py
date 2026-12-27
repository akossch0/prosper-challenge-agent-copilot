#
# SQLite engine. The path comes from PROSPER_DB (default backend/data/prosper.db)
# and is read on every get_engine() call, so tests can point it at a temp file
# by setting the env var; one engine is cached per path.
#

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import MetaData, event
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from .settings import db_path

# Raise this with any change to app/models.py that create_all cannot make by itself (it adds
# tables, never columns). There are no migrations: a database of another version is refused,
# and `make seed` recreates it.
SCHEMA_VERSION = 5

_engines: dict[str, Engine] = {}


def get_engine() -> Engine:
    path = db_path()
    key = str(path)
    engine = _engines.get(key)
    if engine is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # No limit on connections. A route can open a second session while it holds its own (copilot/gate.py announces
        # that way), so with a limit enough routes at once would all wait for each other's.
        engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False}, max_overflow=-1)

        @event.listens_for(engine, "connect")
        def _pragmas(dbapi_conn, _record):  # noqa: ANN001
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

        _engines[key] = engine
    return engine


def dispose_engines() -> None:
    """Close every cached engine (tests, reset)."""
    for engine in _engines.values():
        engine.dispose()
    _engines.clear()


class SchemaMismatch(RuntimeError):
    """The database file was written by a version of the app with other tables or columns."""


def _tables(engine: Engine) -> MetaData:
    found = MetaData()
    found.reflect(engine)
    return found


def init_db() -> None:
    """Create any missing tables. Raises SchemaMismatch for a database of another schema version."""
    from . import models  # noqa: F401  (registers the tables)

    engine = get_engine()
    with engine.connect() as conn:
        found = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
    if found == 0:  # a new file, or one without the stamp (schema 1)
        found = 1 if _tables(engine).tables else SCHEMA_VERSION
    if found != SCHEMA_VERSION:
        raise SchemaMismatch(
            f"The database {db_path()} has schema version {found}, this app needs {SCHEMA_VERSION}. "
            "Run `make seed` to recreate it (it deletes its agents and calls)."
        )
    SQLModel.metadata.create_all(engine)
    _stamp(engine)


def reset_db() -> None:
    """Drop every table in the file, whatever schema wrote it, and create ours."""
    from . import models  # noqa: F401

    engine = get_engine()
    _tables(engine).drop_all(engine)
    SQLModel.metadata.create_all(engine)
    _stamp(engine)


def _stamp(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")


@contextmanager
def session_scope(session: Optional[Session] = None) -> Iterator[Session]:
    """Use the given session, or open one that commits on success."""
    if session is not None:
        yield session
        return
    with Session(get_engine(), expire_on_commit=False) as s:
        yield s
        s.commit()


def get_session() -> Iterator[Session]:
    """FastAPI dependency."""
    with Session(get_engine(), expire_on_commit=False) as s:
        yield s


def utcnow() -> datetime:
    """Aware UTC (SQLModel's datetime columns require tzinfo and return UTC)."""
    return datetime.now(UTC)


def iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.utcoffset() is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.isoformat(timespec="milliseconds") + "Z"
