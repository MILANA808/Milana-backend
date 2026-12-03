import json
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


FIXTURE = Path(__file__).parent / "fixtures" / "ed25519-speccheck.json"


def _verify(vector):
    public_key = bytes.fromhex(vector["public_key"])
    signature = bytes.fromhex(vector["signature"])
    message = bytes.fromhex(vector["message"])
    if len(public_key) != 32 or len(signature) != 64:
        raise ValueError(f"Malformed SpecCheck vector {vector['id']}")
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False


def test_speccheck_fixture_provenance_and_shape():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert fixture["schema"] == "aksi-ed25519-speccheck-fixture-v1"
    assert fixture["source"]["license"] == "Apache-2.0"
    assert fixture["source"]["commit"].startswith("65519336fda78a3d016e947df6d82848aca0c9da")
    assert len(fixture["vectors"]) == 12
    for index, vector in enumerate(fixture["vectors"]):
        assert vector["id"] == index
        assert len(bytes.fromhex(vector["message"])) > 0
        assert len(bytes.fromhex(vector["public_key"])) == 32
        assert len(bytes.fromhex(vector["signature"])) == 64
        assert isinstance(vector["expected_baseline_accept"], bool)


def test_pyca_ed25519_matches_recorded_upstream_speccheck_baseline():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    observed = [_verify(vector) for vector in fixture["vectors"]]
    expected = [vector["expected_baseline_accept"] for vector in fixture["vectors"]]
    assert observed == expected, (
        "PyCA/OpenSSL SpecCheck behavior changed: "
        f"observed={''.join('V' if x else 'X' for x in observed)}, "
        f"expected={''.join('V' if x else 'X' for x in expected)}. "
        "Review the cryptography/OpenSSL version and security policy before updating."
    )


def test_spec_check_runtime_is_recorded(capsys):
    import cryptography
    from cryptography.hazmat.backends.openssl.backend import backend

    print(f"cryptography={cryptography.__version__}; OpenSSL={backend.openssl_version_text()}")
    captured = capsys.readouterr()
    assert "cryptography=" in captured.out
    assert "OpenSSL=" in captured.out
