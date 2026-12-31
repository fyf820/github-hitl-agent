"""故障注入：重复 resume / 非法改参 / 过期决策 / 目标已变（全部不触发真实 GitHub 写）。"""

import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from src.audit_repo import (
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_REJECTED,
    find_by_action_id,
    insert_pending,
)
from src.config import get_config
from src.exceptions import ActionExecutionError
from src.nodes import DATABASE_URL, build_graph, execute_node
from src.registry import ActionRegistry

SANDBOX_REPO = get_config()["SANDBOX_REPO"]
PROPOSAL = {
    "action": "add_issue_comment",
    "repo": SANDBOX_REPO,
    "target_id": 1,
    "params": {"body": "fault injection"},
    "reason": "fault injection fixture",
    "schema_version": "v1.0",
}

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not set")


def _cleanup(action_id: str | None = None, thread_id: str | None = None) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        if action_id:
            conn.execute("DELETE FROM audit_log WHERE action_id = %s", (action_id,))
        if thread_id:
            conn.execute("DELETE FROM checkpoints WHERE thread_id = %s", (thread_id,))


def _pause(thread_id: str, proposal: dict | None = None):
    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        out = graph.invoke(
            {"task": "fault injection", "proposal": dict(proposal or PROPOSAL)},
            {"configurable": {"thread_id": thread_id}},
        )
    assert "__interrupt__" in out
    return out["__interrupt__"][0].value["action_id"]


def _resume(thread_id: str, decision: dict):
    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        return graph.invoke(Command(resume=decision), {"configurable": {"thread_id": thread_id}})


def test_duplicate_resume_does_not_create_second_audit_row():
    tid = f"fi-dup-{uuid.uuid4()}"
    action_id = _pause(tid)
    try:
        decision = {"choice": "reject", "reason": "重复 resume 注入"}
        first = _resume(tid, decision)
        second = _resume(tid, decision)
        assert first["result"] == second["result"]
        with psycopg.connect(DATABASE_URL) as conn:
            rows = conn.execute(
                "SELECT status FROM audit_log WHERE action_id = %s", (action_id,)
            ).fetchall()
        assert rows == [(STATUS_REJECTED,)]
    finally:
        _cleanup(action_id, tid)


@pytest.mark.parametrize("bad_params", [
    {"body": "ok", "action": "merge_pull_request"},
    {"body": "ok", "repo": "evil/repo"},
    {"body": "ok", "target_id": 2},
])
def test_illegal_edit_fields_rejected(bad_params):
    tid = f"fi-edit-{uuid.uuid4()}"
    action_id = _pause(tid)
    try:
        final = _resume(tid, {"choice": "approve_with_edits", "params": bad_params})
        assert "rejected: ValidationError" in final["result"]
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_REJECTED
        assert row["edit_diff"]["after"] == bad_params
    finally:
        _cleanup(action_id, tid)


def test_unknown_choice_marks_failed():
    tid = f"fi-choice-{uuid.uuid4()}"
    action_id = _pause(tid)
    try:
        final = _resume(tid, {"choice": "expired"})
        assert final["result"] == "rejected: unknown choice"
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_FAILED
    finally:
        _cleanup(action_id, tid)


def test_expired_decision_marks_expired():
    action_id = f"fi-expired-{uuid.uuid4()}"
    state = {
        "action_id": action_id,
        "proposal": PROPOSAL,
        "risk_level": "low",
        "expires_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "decision": {"choice": "approve"},
        "audit_log": [],
    }
    with psycopg.connect(DATABASE_URL) as conn:
        insert_pending(
            conn, action_id=action_id, thread_id="fi-expired",
            schema_version="v1.0", proposal=PROPOSAL, risk_level="low",
        )
    try:
        out = execute_node(state)
        assert out["result"] == "skipped: expired"
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_EXPIRED
    finally:
        _cleanup(action_id)


def test_target_changed_marks_failed_and_does_not_call_executor(monkeypatch):
    """目标 issue 已关闭/删除：audit 置 failed、显式报错、execute_fn 不被调用。"""
    called = []
    original_check = ActionRegistry.check_action

    def spy_check(self, action_name, params, context=None):
        entry = original_check(self, action_name, params, context)
        return {**entry, "execute_fn": lambda **kwargs: called.append(kwargs) or {}}

    monkeypatch.setattr(ActionRegistry, "check_action", spy_check)
    monkeypatch.setattr(
        "src.nodes.check_target_open",
        lambda proposal: (False, "target issue state is 'closed'"),
    )
    tid = f"fi-target-{uuid.uuid4()}"
    action_id = _pause(tid)
    try:
        with pytest.raises(ActionExecutionError, match="target precheck failed"):
            _resume(tid, {"choice": "approve"})
        assert called == []
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_FAILED
        assert "closed" in row["result"]
    finally:
        _cleanup(action_id, tid)


def test_target_open_calls_executor_once(monkeypatch):
    """目标仍 open：正常调用 execute_fn 并把审计置 executed。"""
    called = []
    original_check = ActionRegistry.check_action

    def spy_check(self, action_name, params, context=None):
        entry = original_check(self, action_name, params, context)
        return {**entry, "execute_fn": lambda **kwargs: called.append(kwargs) or {"id": 1}}

    monkeypatch.setattr(ActionRegistry, "check_action", spy_check)
    monkeypatch.setattr("src.nodes.check_target_open", lambda proposal: (True, ""))
    tid = f"fi-open-{uuid.uuid4()}"
    action_id = _pause(tid)
    try:
        final = _resume(tid, {"choice": "approve"})
        assert "approved:" in final["result"]
        assert len(called) == 1
        assert called[0]["action_id"] == action_id
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == "executed"
    finally:
        _cleanup(action_id, tid)
