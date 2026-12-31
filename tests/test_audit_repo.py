"""audit_repo CRUD 对真实 Postgres 的验证；每个用例用独立 action_id 并清理。"""

import uuid

import psycopg
import pytest

from src.audit_repo import (
    STATUS_EXECUTED,
    STATUS_PENDING,
    STATUS_REJECTED,
    find_by_action_id,
    insert_pending,
    mark_executed,
    mark_status,
)
from src.config import get_config

DATABASE_URL = get_config()["DATABASE_URL"]

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not set")


@pytest.fixture
def action_id():
    aid = f"test-audit-{uuid.uuid4()}"
    yield aid
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM audit_log WHERE action_id = %s", (aid,))


def _pending(conn, action_id):
    return insert_pending(
        conn,
        action_id=action_id,
        thread_id="test-thread",
        schema_version="v1.0",
        proposal={"action": "add_issue_comment", "params": {"body": "ok"}},
        risk_level="low",
    )


def test_insert_pending_and_find(action_id):
    with psycopg.connect(DATABASE_URL) as conn:
        assert _pending(conn, action_id) is True
        row = find_by_action_id(conn, action_id)
    assert row["status"] == STATUS_PENDING
    assert row["risk_level"] == "low"
    assert row["proposal"]["params"]["body"] == "ok"


def test_duplicate_insert_is_idempotent(action_id):
    with psycopg.connect(DATABASE_URL) as conn:
        assert _pending(conn, action_id) is True
        assert _pending(conn, action_id) is False
        assert find_by_action_id(conn, action_id)["status"] == STATUS_PENDING


def test_mark_executed_once(action_id):
    with psycopg.connect(DATABASE_URL) as conn:
        _pending(conn, action_id)
        assert mark_executed(conn, action_id, result="comment 123") is True
        assert mark_executed(conn, action_id, result="comment 456") is False
        row = find_by_action_id(conn, action_id)
    assert row["status"] == STATUS_EXECUTED
    assert row["result"] == "comment 123"


def test_mark_status_rejected(action_id):
    with psycopg.connect(DATABASE_URL) as conn:
        _pending(conn, action_id)
        assert mark_status(conn, action_id, STATUS_REJECTED, result="CI 没过") is True
        row = find_by_action_id(conn, action_id)
    assert row["status"] == STATUS_REJECTED
    assert row["result"] == "CI 没过"
