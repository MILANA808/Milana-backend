"""
AKSI Ed25519 identity — unified seal for API responses
DID: did:aksi:ed25519:<sha256(pubkey)[:32]>
Keys: AKSI_KEY_DIR or .aksi_keys/
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class AksiCrypto:
    def __init__(self, key_dir: Optional[str] = None):
        self.key_dir = key_dir or os.getenv("AKSI_KEY_DIR", "")
        self.key_source = "ephemeral"
        self._private: Ed25519PrivateKey
        self._public: Ed25519PublicKey
        self._load_or_create()

    def _paths(self) -> Tuple[str, str]:
        base = self.key_dir or ".aksi_keys"
        os.makedirs(base, mode=0o700, exist_ok=True)
        if os.name == "posix":
            os.chmod(base, 0o700)
        return (
            os.path.join(base, "aksi_private_ed25519.pem"),
            os.path.join(base, "aksi_public_ed25519.pem"),
        )

    def _load_file_key(self, priv_path: str) -> None:
        with open(priv_path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise TypeError("AKSI key must be Ed25519")
        if os.name == "posix":
            os.chmod(priv_path, 0o600)
        self._private = key
        self._public = key.public_key()
        self.key_source = "file"

    def _load_or_create(self) -> None:
        # Inject a stable Ed25519 PKCS#8 PEM or DER key as base64 from a secret manager.
        # Never commit this value or the decoded private key to source control.
        encoded = os.getenv("AKSI_PRIVATE_KEY_B64", "").strip()
        if encoded:
            raw = base64.b64decode(encoded, validate=True)
            try:
                key = serialization.load_pem_private_key(raw, password=None)
            except ValueError:
                key = serialization.load_der_private_key(raw, password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise TypeError("AKSI_PRIVATE_KEY_B64 must encode an Ed25519 private key")
            self._private = key
            self._public = key.public_key()
            self.key_source = "environment"
            return

        priv_path, pub_path = self._paths()
        if os.path.isfile(priv_path):
            self._load_file_key(priv_path)
            return

        persist = bool(self.key_dir) or os.getenv("AKSI_PERSIST_KEYS") == "1"
        require_persistent = os.getenv("AKSI_REQUIRE_PERSISTENT_SIGNING_KEY") == "1"
        if not persist and require_persistent:
            raise RuntimeError(
                "Persistent AKSI signing key required; configure AKSI_PRIVATE_KEY_B64, "
                "AKSI_KEY_DIR, or AKSI_PERSIST_KEYS=1"
            )

        key = Ed25519PrivateKey.generate()
        if persist:
            private_pem = key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
            temp_path = None
            try:
                # Write and fsync a complete temporary key before atomically publishing
                # it. A concurrent worker can only observe a complete private key.
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=os.path.dirname(priv_path),
                    prefix=".aksi-private-", delete=False
                ) as temp_file:
                    temp_path = temp_file.name
                    os.chmod(temp_path, 0o600)
                    temp_file.write(private_pem)
                    temp_file.flush()
                    os.fsync(temp_file.fileno())
                try:
                    os.link(temp_path, priv_path)
                except FileExistsError:
                    self._load_file_key(priv_path)
                    return
            finally:
                if temp_path and os.path.exists(temp_path):
                    os.unlink(temp_path)
            public_pem = key.public_key().public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            with open(pub_path, "wb") as f:
                f.write(public_pem)
            if os.name == "posix":
                os.chmod(pub_path, 0o644)
            self.key_source = "file"
        self._private = key
        self._public = key.public_key()

    def public_key_raw(self) -> bytes:
        return self._public.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    def public_key_b64(self) -> str:
        return base64.b64encode(self.public_key_raw()).decode("ascii")

    def public_key_pem(self) -> str:
        return self._public.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")

    def get_did(self) -> str:
        h = hashlib.sha256(self.public_key_raw()).hexdigest()[:32]
        return f"did:aksi:ed25519:{h}"

    def stable_hash(self) -> str:
        seed = os.getenv("RESONANCE_SEED", "AKSI_DIMAX_v3_2026")
        data = f"AKSI|sovereign|2026|{seed}|{self.get_did()}"
        return hashlib.sha256(data.encode()).hexdigest()

    def sign_message(self, message: str) -> str:
        sig = self._private.sign(message.encode("utf-8"))
        return base64.b64encode(sig).decode("ascii")

    def verify_message(self, message: str, signature_b64: str) -> bool:
        """Verify process-local signatures using the pinned strict Ed25519 verifier."""
        return self.verify_message_strict_with_public_key(
            message, signature_b64, self.public_key_b64()
        )

    def seal_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        body = {k: v for k, v in payload.items() if k != "seal"}
        canonical = _canonical(body)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        sig = self.sign_message(canonical)
        return {
            "did": self.get_did(),
            "alg": "Ed25519",
            "hash_sha256": digest,
            "signature": sig,
            "ts": _utc(),
            "kid": f"{self.get_did()}#key-1",
            "label": "AKSI",
        }

    @staticmethod
    def verify_message_with_public_key(
        message: str, signature_b64: str, public_key_b64: str
    ) -> bool:
        """Verify an Ed25519 signature against an independently supplied raw public key."""
        try:
            public_raw = base64.b64decode(public_key_b64, validate=True)
            signature = base64.b64decode(signature_b64, validate=True)
            if len(public_raw) != 32:
                return False
            public_key = Ed25519PublicKey.from_public_bytes(public_raw)
            public_key.verify(signature, message.encode("utf-8"))
            return True
        except Exception:
            return False

    @staticmethod
    def verify_message_strict_with_public_key(
        message: str, signature_b64: str, public_key_b64: str
    ) -> bool:
        """Verify using the strict Ed25519 acceptance behavior of pinned libsodium.

        This is a separate opt-in verifier. Existing compatibility verification
        remains unchanged until all protocol consumers explicitly migrate.
        """
        try:
            from nacl.signing import VerifyKey

            public_raw = base64.b64decode(public_key_b64, validate=True)
            signature = base64.b64decode(signature_b64, validate=True)
            if len(public_raw) != 32 or len(signature) != 64:
                return False
            VerifyKey(public_raw).verify(message.encode("utf-8"), signature)
            return True
        except Exception:
            return False

    @staticmethod
    def verify_seal_with_public_key(
        payload: Dict[str, Any], seal: Dict[str, Any], trusted_public_key_b64: str
    ) -> bool:
        """Verify a seal using a caller-pinned key, not the process-local signer."""
        try:
            public_raw = base64.b64decode(trusted_public_key_b64, validate=True)
            if len(public_raw) != 32 or seal.get("alg") != "Ed25519":
                return False
            public_key = Ed25519PublicKey.from_public_bytes(public_raw)
            expected_did = (
                "did:aksi:ed25519:" + hashlib.sha256(public_raw).hexdigest()[:32]
            )
            if seal.get("did") != expected_did:
                return False
            if seal.get("kid") != f"{expected_did}#key-1":
                return False
            body = {k: v for k, v in payload.items() if k != "seal"}
            canonical = _canonical(body)
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if digest != seal.get("hash_sha256"):
                return False
            return AksiCrypto.verify_message_strict_with_public_key(
                canonical, str(seal.get("signature", "")), trusted_public_key_b64
            )
        except Exception:
            return False

    def verify_seal(self, payload: Dict[str, Any], seal: Dict[str, Any]) -> bool:
        body = {k: v for k, v in payload.items() if k != "seal"}
        canonical = _canonical(body)
        if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != seal.get("hash_sha256"):
            return False
        return self.verify_message(canonical, str(seal.get("signature", "")))

    def get_proof(self) -> Dict[str, Any]:
        ts = _utc()
        body = {
            "did": self.get_did(),
            "name": "АКСИ",
            "timestamp": ts,
            "stableHash": self.stable_hash(),
            "publicKeyB64": self.public_key_b64(),
        }
        payload = _canonical(body)
        return {**body, "signature": self.sign_message(payload), "alg": "Ed25519"}

    def get_proof_stable(self) -> Dict[str, Any]:
        body = {
            "did": self.get_did(),
            "name": "АКСИ",
            "stableHash": self.stable_hash(),
            "publicKeyB64": self.public_key_b64(),
        }
        payload = _canonical(body)
        return {
            **body,
            "signature": self.sign_message(payload),
            "alg": "Ed25519",
            "stable": True,
        }


_crypto: Optional[AksiCrypto] = None


def get_crypto() -> AksiCrypto:
    global _crypto
    if _crypto is None:
        _crypto = AksiCrypto()
    return _crypto
