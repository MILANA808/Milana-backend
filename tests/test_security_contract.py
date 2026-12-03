import asyncio
import base64
import json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import main
from app.core.crypto import AksiCrypto


def test_aksi_proof_is_cryptographically_signed_and_verified():
    result = asyncio.run(main.proof())
    signed = result["proof"]
    verification = result["verification"]

    assert signed["alg"] == "Ed25519"
    assert verification["algorithm"] == "Ed25519"
    assert verification["verified"] is True
    assert verification["scope"] == "signature integrity only"

    body = {k: v for k, v in signed.items() if k not in ("signature", "alg")}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(signed["publicKeyB64"]))
    public_key.verify(base64.b64decode(signed["signature"]), canonical)


def test_health_exposes_signing_key_persistence_mode():
    result = asyncio.run(main.health())
    assert result["signing_key_mode"] in {"environment", "file", "ephemeral", "unavailable"}


def test_ed25519_seal_verifies_against_independently_pinned_public_key(tmp_path):
    signer = AksiCrypto(key_dir=str(tmp_path / "signer"))
    payload = {"answer": "integrity test", "count": 3}
    seal = signer.seal_payload(payload)
    trusted_key = signer.public_key_b64()

    assert AksiCrypto.verify_seal_with_public_key(payload, seal, trusted_key) is True

    other_signer = AksiCrypto(key_dir=str(tmp_path / "other"))
    assert AksiCrypto.verify_seal_with_public_key(
        payload, seal, other_signer.public_key_b64()
    ) is False


def test_ed25519_independent_verifier_rejects_tampering_and_malformed_keys(tmp_path):
    signer = AksiCrypto(key_dir=str(tmp_path / "signer"))
    payload = {"answer": "original"}
    seal = signer.seal_payload(payload)
    trusted_key = signer.public_key_b64()

    tampered_payload = {"answer": "modified"}
    assert AksiCrypto.verify_seal_with_public_key(
        tampered_payload, seal, trusted_key
    ) is False
    assert AksiCrypto.verify_seal_with_public_key(payload, seal, "not-base64!") is False

    malformed_seal = dict(seal)
    malformed_seal["signature"] = "%%%not-base64%%%"
    assert AksiCrypto.verify_seal_with_public_key(
        payload, malformed_seal, trusted_key
    ) is False


def test_ed25519_independent_verifier_rejects_did_and_key_id_substitution(tmp_path):
    signer = AksiCrypto(key_dir=str(tmp_path / "signer"))
    payload = {"event": "test"}
    seal = signer.seal_payload(payload)
    trusted_key = signer.public_key_b64()

    wrong_did = dict(seal, did="did:aksi:ed25519:" + "0" * 32)
    assert AksiCrypto.verify_seal_with_public_key(
        payload, wrong_did, trusted_key
    ) is False

    wrong_kid = dict(seal, kid="did:aksi:ed25519:wrong#key-1")
    assert AksiCrypto.verify_seal_with_public_key(
        payload, wrong_kid, trusted_key
    ) is False


def test_ed25519_rfc8032_test_vector_1():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = bytes.fromhex(
        "9d61b19deffd5a60ba844af492ec2cc4"
        "4449c5697b326919703bac031cae7f60"
    )
    expected_public = (
        "d75a980182b10ab7d54bfed3c964073a"
        "0ee172f3daa62325af021a68f707511a"
    )
    expected_signature = (
        "e5564300c360ac729086e2cc806e828a"
        "84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46b"
        "d25bf5f0595bbe24655141438e7a100b"
    )

    private_key = Ed25519PrivateKey.from_private_bytes(seed)
    from cryptography.hazmat.primitives import serialization
    public_raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    signature = private_key.sign(b"")

    assert public_raw.hex() == expected_public
    assert signature.hex() == expected_signature
    assert AksiCrypto.verify_message_with_public_key(
        "", base64.b64encode(signature).decode("ascii"),
        base64.b64encode(public_raw).decode("ascii")
    )
    assert not AksiCrypto.verify_message_with_public_key(
        "changed", base64.b64encode(signature).decode("ascii"),
        base64.b64encode(public_raw).decode("ascii")
    )
