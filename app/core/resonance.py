"""Resonance — public SHA-256 digest for trace labels; not a digital signature."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime
from typing import Dict

RESONANCE_SEED = os.getenv("RESONANCE_SEED", "AKSI_DIMAX_v3_2026")  # Public compatibility label; never a secret.
DID = os.getenv("AKSI_DID", "did:aksi:ed25519:sovereign-2026")
CONTACT = "aksilove@internet.ru"


def sign_thought(text: str) -> str:
    """Return a timestamped SHA-256 digest; this does not authenticate the author or data."""
    payload = f"{RESONANCE_SEED}|{text}|{datetime.utcnow().isoformat()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sign_short(text: str, n: int = 32) -> str:
    return sign_thought(text)[:n]


def identity_block() -> Dict:
    return {
        "did": DID,
        "contact": CONTACT,
        "agent": "АКСИ",
        "creator": "AKSI Project",
        "sovereign": True,
        "resonance": "SHA-256 digest with a public domain label; not a digital signature",
    }
