"""Account, agent, and session persistence through the shared database adapter."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app import db_backend

DB_PATH = os.getenv("AKSI_SQLITE", "aksi_phase1.db")
SEED = os.getenv("RESONANCE_SEED", "Alfiya_AKSI_DIMAX_v3_2026")


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


PASSWORD_HASH_ITERATIONS = 310_000
PASSWORD_HASH_PREFIX = "pbkdf2_sha256"


def _legacy_hash_pw(password: str, salt: str) -> str:
    """Verify hashes created before PBKDF2 was introduced."""
    return hashlib.sha256(f"{password}|{salt}|{SEED}".encode()).hexdigest()


def _hash_pw(password: str, salt: str) -> str:
    """Create a slow, salted password hash suitable for stored credentials."""
    salt_bytes = bytes.fromhex(salt)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, PASSWORD_HASH_ITERATIONS
    ).hex()
    return f"{PASSWORD_HASH_PREFIX}${PASSWORD_HASH_ITERATIONS}${digest}"


def _verify_pw(password: str, salt: str, stored_hash: str) -> tuple[bool, bool]:
    """Return (valid, needs_upgrade), supporting legacy SHA-256 hashes once."""
    if stored_hash.startswith(f"{PASSWORD_HASH_PREFIX}$"):
        try:
            prefix, iterations_text, expected = stored_hash.split("$", 2)
            if prefix != PASSWORD_HASH_PREFIX:
                return False, False
            iterations = int(iterations_text)
            if iterations < 100_000 or iterations > 2_000_000:
                return False, False
            actual = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations
            ).hex()
            return hmac.compare_digest(actual, expected), False
        except (ValueError, TypeError):
            return False, False
    legacy = _legacy_hash_pw(password, salt)
    valid = hmac.compare_digest(legacy, stored_hash)
    return valid, valid


@contextmanager
def connect():
    with db_backend.connect(DB_PATH) as conn:
        yield conn


def init_db() -> None:
    with connect() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY,
              username TEXT UNIQUE NOT NULL,
              password_hash TEXT NOT NULL,
              salt TEXT NOT NULL,
              email TEXT,
              bio TEXT DEFAULT '',
              did TEXT,
              public_key TEXT,
              created_at TEXT NOT NULL,
              last_login TEXT,
              is_active INTEGER DEFAULT 1
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS agents (
              did TEXT PRIMARY KEY,
              name TEXT,
              model TEXT,
              purpose TEXT,
              public_key TEXT,
              registered_at TEXT,
              reputation_score REAL DEFAULT 0.68,
              is_revoked INTEGER DEFAULT 0
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_sessions (
              token_hash TEXT PRIMARY KEY,
              user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              expires_at REAL NOT NULL,
              created_at TEXT NOT NULL
            )
            """
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at)")


def register_user(username: str, password: str, email: str = "") -> Dict[str, Any]:
    username = username.strip().lower()
    if len(username) < 3:
        raise ValueError("username too short")
    if len(password) < 6:
        raise ValueError("password too short")
    salt = secrets.token_hex(16)
    uid = secrets.token_hex(12)
    did = f"did:aksi:user:{hashlib.sha256((username + uid).encode()).hexdigest()[:32]}"
    with connect() as c:
        try:
            c.execute(
                "INSERT INTO users (id, username, password_hash, salt, email, did, created_at) VALUES (?,?,?,?,?,?,?)",
                (uid, username, _hash_pw(password, salt), salt, email, did, _utc()),
            )
        except Exception as exc:
            if db_backend.is_unique_violation(exc):
                raise ValueError("username taken") from exc
            raise
    return {"id": uid, "username": username, "did": did}


def login_user(username: str, password: str) -> Dict[str, Any]:
    username = username.strip().lower()
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not row or not row["is_active"]:
        raise ValueError("invalid credentials")
    valid, needs_upgrade = _verify_pw(password, row["salt"], row["password_hash"])
    if not valid:
        raise ValueError("invalid credentials")
    with connect() as c:
        if needs_upgrade:
            # Upgrade old fast hashes after a successful login, without a password reset.
            new_salt = secrets.token_hex(16)
            c.execute(
                "UPDATE users SET password_hash=?, salt=?, last_login=? WHERE id=?",
                (_hash_pw(password, new_salt), new_salt, _utc(), row["id"]),
            )
        else:
            c.execute("UPDATE users SET last_login=? WHERE id=?", (_utc(), row["id"]))
    return {
        "id": row["id"],
        "username": row["username"],
        "did": row["did"],
        "email": row["email"],
        "bio": row["bio"] or "",
    }


def get_user(user_id: str) -> Optional[Dict[str, Any]]:
    with connect() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "did": row["did"],
        "email": row["email"],
        "bio": row["bio"] or "",
        "is_active": bool(row["is_active"]),
    }


def register_agent(name: str, model: str, purpose: str, public_key: str = "") -> Dict[str, Any]:
    did = f"did:aksi:agent:{hashlib.sha256((name + model + _utc()).encode()).hexdigest()[:32]}"
    with connect() as c:
        c.execute(
            "INSERT INTO agents (did, name, model, purpose, public_key, registered_at, reputation_score) VALUES (?,?,?,?,?,?,?)",
            (did, name, model, purpose, public_key, _utc(), 0.68),
        )
    return {"did": did, "name": name, "model": model, "purpose": purpose, "reputation_score": 0.68}


def list_agents() -> list:
    with connect() as c:
        rows = c.execute("SELECT * FROM agents WHERE is_revoked=0 ORDER BY registered_at DESC").fetchall()
    return [dict(r) for r in rows]


def create_session(user_id: str, token: str, expires_at: float) -> None:
    """Persist only a one-way token digest; never store bearer tokens in SQLite."""
    if not user_id or not token:
        raise ValueError("user_id and token are required")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as c:
        c.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (datetime.now(timezone.utc).timestamp(),))
        c.execute(
            "INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at) VALUES (?,?,?,?)",
            (digest, user_id, float(expires_at), _utc()),
        )


def get_session_user(token: str) -> Optional[str]:
    """Return the active user's ID for a valid, unexpired bearer token."""
    if not token:
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).timestamp()
    with connect() as c:
        row = c.execute(
            """
            SELECT s.user_id
            FROM auth_sessions AS s
            JOIN users AS u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (digest, now),
        ).fetchone()
        c.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))
    return str(row["user_id"]) if row else None


def revoke_session(token: str) -> None:
    """Revoke a bearer token without retaining its plaintext value."""
    if not token:
        return
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with connect() as c:
        c.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (digest,))
