"""Resonance — public SHA-256 digest for trace labels; not a digital signature."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime
from typing import Dict

RESONANCE_SEED = os.getenv("RESONANCE_SEED", "AKSI_DIMAX_v3_2026")  # Public compatibility label; never a secret.
def get_did() -> str | None:
    """Return the DID derived from the active Ed25519 public key, never a placeholder."""
    try:
        from app.core.crypto import get_crypto
        return get_crypto().get_did()
    except Exception:
        return None


CONTACT = "aksilove@internet.ru"


def sign_thought(text: str) -> str:
    """Return a timestamped SHA-256 digest; this does not authenticate the author or data."""
    payload = f"{RESONANCE_SEED}|{text}|{datetime.utcnow().isoformat()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sign_short(text: str, n: int = 32) -> str:
    return sign_thought(text)[:n]


def identity_block() -> Dict:
    return {
        "did": get_did(),
        "contact": CONTACT,
        "agent": "АКСИ",
        "creator": "AKSI Project",
        "sovereign": True,
        "resonance": "SHA-256 digest with a public domain label; not a digital signature",
    }
