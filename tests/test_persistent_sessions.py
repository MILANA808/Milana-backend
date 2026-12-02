"""Persistent bearer-session storage regression tests."""
import importlib
import sqlite3


def test_session_survives_module_reload_and_only_digest_is_stored(tmp_path, monkeypatch):
    db_path = tmp_path / "phase1.sqlite3"
    monkeypatch.setenv("AKSI_SQLITE", str(db_path))
    import app.db_sqlite as db
    db = importlib.reload(db)
    db.init_db()

    # Insert a minimal user row through the same public registration API.
    user = db.register_user("persist-user", "correct-horse-battery", "test@example.invalid")
    token = "test-token-with-enough-randomness"
    db.create_session(token, user["id"])

    db = importlib.reload(db)
    assert db.get_session_user_id(token) == user["id"]
    assert db.get_session_user_id("wrong-token") is None

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT token_hash FROM auth_sessions").fetchall()
    assert len(rows) == 1
    assert rows[0][0] != token
    assert len(rows[0][0]) == 64


def test_revoked_session_is_invalid_after_reload(tmp_path, monkeypatch):
    db_path = tmp_path / "phase1.sqlite3"
    monkeypatch.setenv("AKSI_SQLITE", str(db_path))
    import app.db_sqlite as db
    db = importlib.reload(db)
    db.init_db()
    user = db.register_user("revoke-user", "correct-horse-battery", "")
    token = "another-test-token-with-randomness"
    db.create_session(token, user["id"])
    db.revoke_session(token)
    assert db.get_session_user_id(token) is None
