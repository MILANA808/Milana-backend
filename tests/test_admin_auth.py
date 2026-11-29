import pytest
from fastapi import HTTPException

from app.api import admin


def test_admin_api_fails_closed_when_secret_is_not_configured(monkeypatch):
    monkeypatch.setattr(admin, "ADMIN_TOKEN", "")
    with pytest.raises(HTTPException) as exc:
        admin._require_admin("Bearer aksi-admin-dev", None)
    assert exc.value.status_code == 503


def test_admin_api_rejects_wrong_token_and_accepts_configured_token(monkeypatch):
    monkeypatch.setattr(admin, "ADMIN_TOKEN", "test-only-random-secret")
    with pytest.raises(HTTPException) as exc:
        admin._require_admin("Bearer wrong", None)
    assert exc.value.status_code == 401
    admin._require_admin("Bearer test-only-random-secret", None)
