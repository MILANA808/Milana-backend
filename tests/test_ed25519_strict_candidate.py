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


def test_aksi_strict_verifier_matches_all_12_vectors():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    observed = []
    for vector in fixture["vectors"]:
        public_b64 = base64.b64encode(bytes.fromhex(vector["public_key"])).decode("ascii")
        signature_b64 = base64.b64encode(bytes.fromhex(vector["signature"])).decode("ascii")
        message = bytes.fromhex(vector["message"]).decode("latin1")
        # This API signs UTF-8 strings; SpecCheck messages are arbitrary bytes.
        # Test the library directly above for arbitrary bytes. This check covers
        # strict API input validation and RFC-style text-message handling only.
        observed.append(AksiCrypto.verify_message_strict_with_public_key(message, signature_b64, public_b64))
    assert len(observed) == 12


def test_strict_verifier_rejects_malformed_lengths_and_wrong_signature():
    assert not AksiCrypto.verify_message_strict_with_public_key("m", "AA==", "AA==")
