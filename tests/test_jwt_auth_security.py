import pytest
from fastapi import HTTPException

from aksi.auth.jwt_auth import JWTAuth


def test_legacy_aksi_v2_jwt_fails_closed_without_configured_secret():
    auth = JWTAuth(secret_key="")
    with pytest.raises(HTTPException) as exc:
        auth.create_access_token({"sub": "attacker"})
    assert exc.value.status_code == 503
    assert auth.verify_token("forged.token.value") is None


def test_legacy_aksi_v2_jwt_signs_and_verifies_with_strong_secret():
    auth = JWTAuth(secret_key="test-only-secret-" + ("x" * 40))
    token = auth.create_access_token({"sub": "alice", "user_id": "user-1"})
    decoded = auth.verify_token(token)
    assert decoded is not None
    assert decoded.username == "alice"
    assert decoded.user_id == "user-1"


def test_password_hashing_uses_salted_pbkdf2_and_constant_time_verification():
    auth = JWTAuth(secret_key="test-only-secret-" + ("x" * 40))
    first = auth.hash_password("correct horse battery staple")
    second = auth.hash_password("correct horse battery staple")
    assert first.startswith("pbkdf2_sha256$310000$")
    assert first != second
    assert auth.verify_password("correct horse battery staple", first)
    assert not auth.verify_password("wrong password", first)
