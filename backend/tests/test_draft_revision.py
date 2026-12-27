"""Draft revisions: a write that started from an old draft changes nothing."""

import threading

from app import store
from app.db import session_scope

AGENT = "/api/agents/clinic_scheduler"


def draft_of(client):
    return client.get(AGENT).json()["draft"]


def test_every_write_raises_the_revision(client):
    d = draft_of(client)
    assert d["revision"] == 1
    r = client.put(f"{AGENT}/draft", json={"config": d["config"], "base_revision": 1}).json()
    assert r["draft"]["revision"] == 2
    ops = [{"op": "replace", "path": "/persona", "value": "Short."}]
    assert client.post(f"{AGENT}/draft/patch", json={"ops": ops, "dry_run": True}).json()["revision"] == 2
    assert client.post(f"{AGENT}/draft/patch", json={"ops": ops, "base_revision": 2}).json()["revision"] == 3
    assert client.patch(AGENT, json={"name": "New"}).json()["draft"]["revision"] == 4
    assert client.post(f"{AGENT}/versions/1/restore").json()["draft"]["revision"] == 5


def test_a_stale_save_or_patch_writes_nothing_and_returns_the_current_draft(client):
    old = draft_of(client)
    theirs = {**old["config"], "persona": "Theirs."}
    assert client.put(f"{AGENT}/draft", json={"config": theirs, "base_revision": 1}).status_code == 200
    ops = [{"op": "replace", "path": "/persona", "value": "Ours."}]
    for r in (
        client.put(f"{AGENT}/draft", json={"config": {**old["config"], "persona": "Ours."}, "base_revision": 1}),
        client.post(f"{AGENT}/draft/patch", json={"ops": ops, "base_revision": 1}),
    ):
        detail = r.json()["detail"]
        assert r.status_code == 409 and detail["code"] == "stale_draft"
        assert (detail["base_revision"], detail["revision"], detail["draft"]["revision"]) == (1, 2, 2)
        assert detail["draft"]["config"]["persona"] == "Theirs."
    now = draft_of(client)
    assert now["revision"] == 2 and now["config"]["persona"] == "Theirs."
    # A client that names no revision still saves, as before.
    assert client.put(f"{AGENT}/draft", json={"config": old["config"]}).json()["draft"]["revision"] == 3


def test_two_writers_from_the_same_revision_cannot_both_win(client):
    config = draft_of(client)["config"]
    gate, wins, losses = threading.Barrier(6), [], []

    def write(i):
        gate.wait()
        try:
            with session_scope() as s:
                store.save_draft(s, "clinic_scheduler", {**config, "persona": f"writer {i}"}, base_revision=1)
            wins.append(i)
        except store.StaleDraft:
            losses.append(i)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wins) == 1 and len(losses) == 5
    now = draft_of(client)
    assert now["revision"] == 2 and now["config"]["persona"] == f"writer {wins[0]}"
