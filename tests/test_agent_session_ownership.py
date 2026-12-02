from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from aksi import api


@pytest.fixture
def isolated_agent_sessions(monkeypatch):
    original = api._agent_sessions.copy()
    api._agent_sessions.clear()
    monkeypatch.setattr(
        api,
        "create_agent",
        lambda session_id=None: SimpleNamespace(
            session_id=session_id or "generated-session",
            get_state=lambda: {"ok": True},
            close=lambda: None,
        ),
    )
    yield
    api._agent_sessions.clear()
    api._agent_sessions.update(original)


def test_agent_session_is_reused_only_by_its_owner(isolated_agent_sessions):
    first = api.get_or_create_agent("shared-session", "user-a")
    assert api.get_or_create_agent("shared-session", "user-a") is first

    with pytest.raises(HTTPException) as exc:
        api.get_or_create_agent("shared-session", "user-b")

    assert exc.value.status_code == 404


def test_agent_session_lookup_hides_foreign_and_missing_sessions(isolated_agent_sessions):
    api.get_or_create_agent("private-session", "user-a")

    for session_id, user_id in (
        ("private-session", "user-b"),
        ("does-not-exist", "user-a"),
    ):
        with pytest.raises(HTTPException) as exc:
            api._get_owned_agent(session_id, user_id)
        assert exc.value.status_code == 404


def test_agent_session_requires_authenticated_user_id(isolated_agent_sessions):
    with pytest.raises(HTTPException) as exc:
        api.get_or_create_agent("session", None)

    assert exc.value.status_code == 401
