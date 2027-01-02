"""图节点 prepare / approval_gate / execute（自己写）。

从 demo_interrupt.py 迁移：
- interrupt() 必须是 approval_gate 第一行，之前零副作用
- execute 是唯一外部写节点；先写 pending 审计再调 GitHub
"""

import importlib.metadata
import uuid
from datetime import datetime, timedelta, timezone
from typing import TypedDict

import httpx
import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import START, END, StateGraph
from langgraph.types import interrupt
from pydantic import ValidationError

from .audit_repo import (
    STATUS_EXPIRED,
    STATUS_FAILED,
    STATUS_EXECUTED,
    STATUS_REJECTED,
    find_by_action_id,
    insert_pending,
    mark_executed,
    mark_status,
)
from .config import get_config
from .exceptions import (
    ActionExecutionError,
    ActionNotRegisteredError,
    ActionParameterError,
    ActionPreconditionError,
)
from .github_client import read_client
from .model_client import propose_with_model
from .registry import ActionRegistry
from .schemas import PendingAction

DATABASE_URL = get_config()["DATABASE_URL"]


def step0_check() -> None:
    try:
        version = importlib.metadata.version("langgraph")
        print(f"[Step 0] langgraph {version} ready -> start Step 1")
    except importlib.metadata.PackageNotFoundError:
        print('[Step 0] langgraph not installed -> pip install "langgraph>=1.3,<2"')


class State(TypedDict):
    task: str
    action_id: str
    proposal: dict
    risk_level: str
    expires_at: str
    decision: dict | None
    audit_log: list[dict]
    result: str
    model_usage: dict


def prepare_node(state, config):
    """生成 action_id / 定级 / 过期时间并落 pending 审计；无外部写动作。"""
    action_id = str(uuid.uuid4())
    # 生产路径只传 task，由百炼模型基于只读结构化上下文生成 Proposal；
    # state["proposal"] 显式覆盖仅用于故障注入测试，CLI 不暴露该入口。
    if state.get("proposal") is None:
        with read_client() as client:
            raw_proposal, model_usage = propose_with_model(
                state["task"], client, get_config()["SANDBOX_REPO"]
            )
    else:
        raw_proposal = dict(state["proposal"])
        model_usage = {"provider": "override", "retries": 0, "usage": {}}
    server = {
        "risk_level": ActionRegistry().check_action(
            raw_proposal["action"], raw_proposal["params"]
        )["risk_level"],
        "action_id": action_id,
        "expires_at": datetime.now(timezone.utc) + timedelta(hours=24),
    }
    pending = PendingAction.model_validate({"proposal": raw_proposal, **server})
    proposal = pending.proposal.model_dump(mode="json")

    thread_id = config["configurable"]["thread_id"]
    with psycopg.connect(DATABASE_URL) as conn:
        insert_pending(
            conn=conn,
            action_id=action_id,
            thread_id=thread_id,
            schema_version=pending.proposal.schema_version,
            proposal=proposal,
            risk_level=pending.risk_level,
        )
    return {
        "proposal": proposal,
        "action_id": action_id,
        "risk_level": pending.risk_level,
        "expires_at": pending.expires_at.isoformat(),
        "model_usage": model_usage,
    }


def approval_gate_node(state):
    """第一行即 interrupt()，节点内无任何副作用。"""
    decision = interrupt({
        "action_id": state["action_id"],
        "proposal": state["proposal"],
        "risk_level": state["risk_level"],
        "expires_at": state["expires_at"],
        "ui_hint": f"请审批 action_id={state['action_id']} 的操作：{state['proposal']['action']}",
    })
    return {"decision": decision}


def check_target_open(proposal: dict) -> tuple[bool, str]:
    """用只读 PAT 复查目标 issue 是否仍为 open；返回 (是否放行, 原因)。"""
    config = get_config()
    if proposal.get("repo") != config["SANDBOX_REPO"]:
        return False, "repo outside sandbox"
    token = config["GITHUB_READ_PAT"]
    if not token:
        return False, "GITHUB_READ_PAT not set"
    url = f"https://api.github.com/repos/{proposal['repo']}/issues/{proposal['target_id']}"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    try:
        response = httpx.get(url, headers=headers, timeout=10.0)
    except httpx.HTTPError as exc:
        return False, f"target check failed: {type(exc).__name__}"
    if response.status_code == 404:
        return False, "target issue not found (404)"
    if response.status_code != 200:
        return False, f"target check failed: HTTP {response.status_code}"
    state = response.json().get("state")
    if state != "open":
        return False, f"target issue state is '{state}'"
    return True, ""


def execute_node(state):
    """唯一外部写节点：审计幂等 → 决策/改参校验 → 占状态 → 调 execute_fn → 回写结果。"""
    action_id = state["action_id"]
    decision = state["decision"] or {}
    choice = decision.get("choice")
    proposal = state["proposal"]
    audit_log = state.get("audit_log", [])

    with psycopg.connect(DATABASE_URL) as conn:
        row = find_by_action_id(conn, action_id)
        if row is None:
            return {"result": "rejected: action_id not in audit_log", "audit_log": audit_log}
        if row["status"] != "pending":
            return {"result": f"skipped: already {row['status']} (audit_log)", "audit_log": audit_log}

        if datetime.now(timezone.utc) > datetime.fromisoformat(state["expires_at"]):
            mark_status(conn, action_id, STATUS_EXPIRED, result="expired before execution")
            return {"result": "skipped: expired", "audit_log": audit_log}

        if choice == "reject":
            reason = (decision.get("reason") or "").strip()
            if not reason:
                return {"result": "rejected: reason required", "audit_log": audit_log}
            mark_status(conn, action_id, STATUS_REJECTED, result=reason, decision=decision)
            return {"result": f"rejected: {reason}", "audit_log": audit_log + [
                {"action_id": action_id, "status": STATUS_REJECTED, "reason": reason}
            ]}

        if choice not in ("approve", "approve_with_edits"):
            mark_status(conn, action_id, STATUS_FAILED, result="unknown choice")
            return {"result": "rejected: unknown choice", "audit_log": audit_log}

        edited_params = decision.get("params") if choice == "approve_with_edits" else None
        try:
            validated = PendingAction.model_validate({
                "proposal": {**proposal, **({"params": edited_params} if edited_params is not None else {})},
                "risk_level": row["risk_level"],
                "action_id": action_id,
                "expires_at": state["expires_at"],
            })
            entry = ActionRegistry().check_action(
                validated.proposal.action, validated.proposal.params.model_dump()
            )
        except (ValidationError, ActionNotRegisteredError, ActionParameterError, ActionPreconditionError) as exc:
            reason = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"
            rejected_diff = (
                {"before": proposal["params"], "after": edited_params}
                if edited_params is not None else None
            )
            mark_status(
                conn, action_id, STATUS_REJECTED, result=reason,
                decision=decision, edit_diff=rejected_diff,
            )
            return {"result": f"rejected: {reason}", "audit_log": audit_log + [
                {"action_id": action_id, "status": STATUS_REJECTED, "reason": reason}
            ]}

        if entry["execute_fn"] is None:
            mark_status(conn, action_id, STATUS_FAILED, result="execute_fn not implemented")
            return {"result": "rejected: execute_fn not implemented", "audit_log": audit_log}

        edit_diff = (
            {"before": proposal["params"], "after": edited_params}
            if edited_params is not None else None
        )
        # 执行前复查目标状态；不通过则审计置 failed 并显式报错
        target_ok, target_reason = check_target_open(proposal)
        if not target_ok:
            mark_status(conn, action_id, STATUS_FAILED, result=target_reason, decision=decision)
            conn.commit()
            raise ActionExecutionError(f"target precheck failed: {target_reason}")

        # 先原子占住 pending -> executed，再离开事务去调 GitHub
        claimed = mark_executed(
            conn, action_id, decision=decision, edit_diff=edit_diff,
            approver=decision.get("approver"),
        )
        if not claimed:
            return {"result": "skipped: already executed (audit_log)", "audit_log": audit_log}

    try:
        out = entry["execute_fn"](
            repo=proposal["repo"],
            target_id=proposal["target_id"],
            params=validated.proposal.params.model_dump(),
            action_id=action_id,
        )
    except Exception as exc:
        with psycopg.connect(DATABASE_URL) as conn:
            mark_status(conn, action_id, STATUS_FAILED, result=f"{type(exc).__name__}: {exc}",
                        expected_status=STATUS_EXECUTED)
        return {"result": f"failed: {type(exc).__name__}: {exc}", "audit_log": audit_log}

    with psycopg.connect(DATABASE_URL) as conn:
        mark_status(conn, action_id, "executed", result=str(out),
                    expected_status=STATUS_EXECUTED)
    return {"result": f"approved: {out}", "audit_log": audit_log + [
        {"action_id": action_id, "status": "executed", "params": validated.proposal.params.model_dump()}
    ]}


def build_graph(saver: PostgresSaver):
    """在 with PostgresSaver.from_conn_string(DATABASE_URL) as saver: 内调用。"""
    return (
        StateGraph(State)
        .add_node("prepare", prepare_node)
        .add_node("approvalGate", approval_gate_node)
        .add_node("execute", execute_node)
        .add_edge(START, "prepare")
        .add_edge("prepare", "approvalGate")
        .add_edge("approvalGate", "execute")
        .add_edge("execute", END)
        .compile(checkpointer=saver)
    )
