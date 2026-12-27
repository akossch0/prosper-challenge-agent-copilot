"""Many open pages at once: a route holds a session and opens a second one while the first is still open."""

import threading

from sqlmodel import text

from app.db import init_db, session_scope

THREADS = 40  # what the server runs routes in


def test_every_thread_can_hold_two_sessions(tmp_db):
    init_db()
    all_hold_one = threading.Barrier(THREADS)
    failed = []

    def route():
        try:
            with session_scope() as outer:
                outer.exec(text("SELECT 1"))
                all_hold_one.wait(timeout=20)
                with session_scope() as inner:
                    inner.exec(text("SELECT 1"))
        except Exception as e:
            failed.append(repr(e))
            all_hold_one.abort()

    threads = [threading.Thread(target=route) for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert failed == []
