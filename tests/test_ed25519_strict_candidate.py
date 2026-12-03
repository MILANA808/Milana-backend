import base64
import json
from pathlib import Path

import nacl
from nacl.signing import VerifyKey

from app.core.crypto import AksiCrypto


FIXTURE = Path(__file__).parent / "fixtures" / "ed25519-speccheck.json"
STRICT_EXPECTED = [False, False, False, True, False, False, False, False, False, False, False, False]


def test_libsodium_strict_candidate_matches_selected_profile_bitmap():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    observed = []
    for vector in fixture["vectors"]:
        try:
            VerifyKey(bytes.fromhex(vector["public_key"])).verify(
                bytes.fromhex(vector["message"]),
                bytes.fromhex(vector["signature"]),
            )
            observed.append(True)
        except Exception:
            observed.append(False)
    assert observed == STRICT_EXPECTED, (
        f"PyNaCl {nacl.__version__} strict bitmap changed: "
        f"{''.join('V' if value else 'X' for value in observed)}"
    )


def test_aksi_strict_api_passes_rfc8032_vector_and_rejects_mutation():
    public_hex = "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
    signature = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555"
        "fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    public_b64 = base64.b64encode(bytes.fromhex(public_hex)).decode("ascii")
    signature_b64 = base64.b64encode(signature).decode("ascii")
    assert AksiCrypto.verify_message_strict_with_public_key("", signature_b64, public_b64)
    changed = bytearray(signature)
    changed[0] ^= 1
    changed_b64 = base64.b64encode(changed).decode("ascii")
    assert not AksiCrypto.verify_message_strict_with_public_key("", changed_b64, public_b64)


def test_strict_verifier_rejects_malformed_lengths():
    assert not AksiCrypto.verify_message_strict_with_public_key("m", "AA==", "AA==")
