"""Tests for bearer-session dialogue backup and restore."""
import asyncio
from pathlib import Path

import pytest

from app.core import memory
from app.api import chat


@pytest.fixture
def isolated_memory_db(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "DB_PATH", Path(tmp_path) / "dialogue.sqlite3")
    memory.init()


def test_export_returns_only_the_requested_session_history(isolated_memory_db):
    memory.append("a" * 32, "user", "private A")
    memory.append("a" * 32, "assistant", "answer A")
    memory.append("b" * 32, "user", "private B")

    backup = asyncio.run(
        chat.export_history_backup(chat.HistoryBackupExportRequest(session_id="a" * 32))
    )
    assert backup["format"] == "AKSI_DIALOGUE_BACKUP"
    assert backup["version"] == 1
    assert backup["session_id"] == "a" * 32
    assert [item["content"] for item in backup["messages"]] == ["private A", "answer A"]
    assert all(item["content"] != "private B" for item in backup["messages"])


def test_restore_replaces_only_the_selected_session(isolated_memory_db):
    sid = "c" * 32
    memory.append(sid, "user", "old message")
    body = chat.HistoryBackupRestoreRequest(
        format="AKSI_DIALOGUE_BACKUP",
        version=1,
        session_id=sid,
        messages=[
            {"role": "user", "content": "restored question", "ts": "2026-12-01T10:00:00+00:00"},
            {"role": "assistant", "content": "restored answer", "ts": "2026-12-01T10:00:01+00:00"},
        ],
    )
    result = asyncio.run(chat.restore_history_backup(body))
    assert result["restored_messages"] == 2
    assert [item["content"] for item in memory.history(sid)] == [
        "restored question", "restored answer"
    ]


def test_invalid_backup_does_not_destroy_existing_history(isolated_memory_db):
    sid = "d" * 32
    memory.append(sid, "user", "keep this")
    body = chat.HistoryBackupRestoreRequest(
        format="AKSI_DIALOGUE_BACKUP",
        version=1,
        session_id=sid,
        messages=[{"role": "system", "content": "bad role", "ts": "2026-12-01T10:00:00+00:00"}],
    )
    with pytest.raises(Exception) as exc:
        asyncio.run(chat.restore_history_backup(body))
    assert getattr(exc.value, "status_code", None) == 400
    assert [item["content"] for item in memory.history(sid)] == ["keep this"]


def test_restore_rejects_wrong_format(isolated_memory_db):
    body = chat.HistoryBackupRestoreRequest(
        format="wrong",
        version=1,
        session_id="e" * 32,
        messages=[],
    )
    with pytest.raises(Exception) as exc:
        asyncio.run(chat.restore_history_backup(body))
    assert getattr(exc.value, "status_code", None) == 400
