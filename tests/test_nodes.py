"""nodes.py 图流程验证：只用不会触发 GitHub 真实写的决策路径。"""

import uuid

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from src.audit_repo import STATUS_FAILED, STATUS_REJECTED, find_by_action_id
from src.nodes import DATABASE_URL, build_graph, check_target_open

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not set")

PROPOSAL = {
    "action": "add_issue_comment",
    "repo": "fyf820/hitl-agent-sandbox",
    "target_id": 1,
    "params": {"body": "please review"},
    "reason": "sandbox fixture",
    "schema_version": "v1.0",
}


def _run(decision):
    """跑一次中断+恢复，返回 (final_state, action_id)；清理审计行由调用方 fixture 负责。"""
    thread_id = f"test-nodes-{uuid.uuid4()}"
    cfg = {"configurable": {"thread_id": thread_id}}
    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        paused = graph.invoke({"task": "test", "proposal": dict(PROPOSAL)}, cfg)
        assert "__interrupt__" in paused
        action_id = paused["__interrupt__"][0].value["action_id"]
        final = graph.invoke(Command(resume=decision), cfg)
    return final, action_id


def _cleanup(action_id):
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM audit_log WHERE action_id = %s", (action_id,))


def test_reject_marks_audit_without_github_write():
    final, action_id = _run({"choice": "reject", "reason": "CI 没过"})
    try:
        assert "rejected: CI 没过" in final["result"]
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_REJECTED
        assert row["result"] == "CI 没过"
    finally:
        _cleanup(action_id)


def test_illegal_edits_rejected():
    final, action_id = _run({"choice": "approve_with_edits", "params": {"body": "   "}})
    try:
        assert "rejected:" in final["result"]
        with psycopg.connect(DATABASE_URL) as conn:
            row = find_by_action_id(conn, action_id)
        assert row["status"] == STATUS_REJECTED
        assert row["edit_diff"]["after"] == {"body": "   "}
    finally:
        _cleanup(action_id)


def test_wrong_repo_fails_before_http_call(monkeypatch):
    monkeypatch.setattr("src.nodes.check_target_open", lambda proposal: (True, ""))
    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        cfg = {"configurable": {"thread_id": f"test-nodes-{uuid.uuid4()}"}}
        paused = graph.invoke({"task": "test", "proposal": {**PROPOSAL, "repo": "evil/repo"}}, cfg)
        assert "__interrupt__" in paused
        action_id = paused["__interrupt__"][0].value["action_id"]
        try:
            final = graph.invoke(Command(resume={"choice": "approve"}), cfg)
            assert "failed: ActionExecutionError" in final["result"]
            with psycopg.connect(DATABASE_URL) as conn:
                row = find_by_action_id(conn, action_id)
            assert row["status"] == STATUS_FAILED
        finally:
            _cleanup(action_id)


def test_check_target_open_rejects_repo_outside_sandbox(monkeypatch):
    """非 sandbox 仓库在发任何 HTTP 请求前就被拒绝。"""
    called = []
    monkeypatch.setattr("src.nodes.httpx.get", lambda *a, **kw: called.append(a))
    ok, reason = check_target_open({"repo": "evil/repo", "target_id": 1})
    assert (ok, reason) == (False, "repo outside sandbox")
    assert called == []


def test_prepare_generates_proposal_from_read_client(monkeypatch):
    """只传 task 时，prepare_node 用只读 client 调 propose_with_model（百炼），再进审批门。"""
    calls = []
    sentinel = object()

    class FakeClientCM:
        def __enter__(self):
            return sentinel

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("src.nodes.read_client", lambda: FakeClientCM())
    monkeypatch.setattr(
        "src.nodes.propose_with_model",
        lambda task, client, repo: calls.append((task, client, repo))
        or (dict(PROPOSAL), {"provider": "dashscope", "model": "qwen3.8-flash", "retries": 0, "usage": {}}),
    )

    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        cfg = {"configurable": {"thread_id": f"test-nodes-{uuid.uuid4()}"}}
        paused = graph.invoke({"task": "真实任务"}, cfg)
        assert "__interrupt__" in paused
        action_id = paused["__interrupt__"][0].value["action_id"]
        try:
            assert calls == [("真实任务", sentinel, PROPOSAL["repo"])]
            assert paused["__interrupt__"][0].value["proposal"] == PROPOSAL
            with psycopg.connect(DATABASE_URL) as conn:
                row = find_by_action_id(conn, action_id)
            assert row["status"] == "pending"
            assert row["proposal"] == PROPOSAL
        finally:
            _cleanup(action_id)
