from __future__ import annotations

import sqlite3
import time

from app import db_sqlite


def test_session_round_trip_stores_only_token_digest(tmp_path, monkeypatch):
    database = tmp_path / "auth.sqlite3"
    monkeypatch.setattr(db_sqlite, "DB_PATH", str(database))
    db_sqlite.init_db()
    user = db_sqlite.register_user("session-user", "correct-horse-battery", "user@example.test")
    token = "opaque-bearer-token-for-test"

    db_sqlite.create_session(user["id"], token, time.time() + 60)

    assert db_sqlite.get_session_user(token) == user["id"]
    assert db_sqlite.get_session_user("wrong-token") is None

    with sqlite3.connect(database) as connection:
        stored = connection.execute("SELECT token_hash FROM auth_sessions").fetchone()[0]
    assert stored != token
    assert len(stored) == 64

    db_sqlite.revoke_session(token)
    assert db_sqlite.get_session_user(token) is None


def test_expired_session_is_rejected_and_cleaned(tmp_path, monkeypatch):
    database = tmp_path / "auth-expired.sqlite3"
    monkeypatch.setattr(db_sqlite, "DB_PATH", str(database))
    db_sqlite.init_db()
    user = db_sqlite.register_user("expired-user", "correct-horse-battery")
    token = "expired-bearer-token"

    db_sqlite.create_session(user["id"], token, time.time() - 1)

    assert db_sqlite.get_session_user(token) is None
    with sqlite3.connect(database) as connection:
        count = connection.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0]
    assert count == 0


def test_inactive_user_session_is_rejected(tmp_path, monkeypatch):
    database = tmp_path / "auth-inactive.sqlite3"
    monkeypatch.setattr(db_sqlite, "DB_PATH", str(database))
    db_sqlite.init_db()
    user = db_sqlite.register_user("inactive-user", "correct-horse-battery")
    token = "inactive-bearer-token"
    db_sqlite.create_session(user["id"], token, time.time() + 60)

    with db_sqlite.connect() as connection:
        connection.execute("UPDATE users SET is_active=0 WHERE id=?", (user["id"],))

    assert db_sqlite.get_session_user(token) is None
