import os

import pytest

# Seeding imports 600 synthetic calls; the suite skips them (test_synthetic.py covers it).
os.environ.setdefault("PROSPER_SYNTHETIC", "0")
# The recordings and several tests are about the older calls. test_labels_unreachable.py also takes the demo's,
# which the app starts with.
os.environ.setdefault("PROSPER_CALLS", "old")
# Scenario runs judge unclear collected values with an LLM; unit tests never call it.
os.environ.setdefault("PROSPER_PROVENANCE", "0")
# So do the calls of test callers; test_judging.py turns the readers on with a fake model.
os.environ.setdefault("PROSPER_READERS", "0")

from tests.helpers import FakeFlowManager, RecordingHooks


@pytest.fixture
def fm():
    return FakeFlowManager()


@pytest.fixture
def hooks():
    return RecordingHooks()


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """A fresh SQLite file as PROSPER_DB, with no engine cached from another test."""
    from app import db

    path = tmp_path / "test.db"
    monkeypatch.setenv("PROSPER_DB", str(path))
    db.dispose_engines()
    yield path
    db.dispose_engines()


@pytest.fixture
def client(tmp_db, monkeypatch):
    """The API on a temp database; the lifespan creates the tables and seeds the baselines."""
    from fastapi.testclient import TestClient

    from app.server import create_app

    monkeypatch.delenv("DEV", raising=False)
    with TestClient(create_app()) as c:
        yield c
