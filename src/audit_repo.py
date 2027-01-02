"""audit_log 表的纯 CRUD DAO；不做权限判断，不含凭证与网络调用。

调用方负责连接与事务：
    with psycopg.connect(DATABASE_URL) as conn:
        insert_pending(conn, ...)

表结构见 db/init.sql；action_id 是 PRIMARY KEY，用于幂等。
"""

import json
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

STATUS_PENDING = "pending"
STATUS_EXECUTED = "executed"
STATUS_REJECTED = "rejected"
STATUS_SKIPPED = "skipped"
STATUS_EXPIRED = "expired"
STATUS_FAILED = "failed"


def _jsonb(value: Any) -> Jsonb | None:
    """把 dict / Pydantic 模型 / 字符串统一转成psycopg的 JSONB 参数。"""
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    if isinstance(value, str):
        value = json.loads(value)
    return Jsonb(value)


def insert_pending(
    conn: psycopg.Connection,
    *,
    action_id: str,
    thread_id: str,
    schema_version: str,
    proposal: Any,
    risk_level: str,
) -> bool:
    """写入 pending 审计行。已存在同 action_id 时返回 False（幂等，不覆盖）。"""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            INSERT INTO audit_log (
                action_id, thread_id, schema_version, proposal, risk_level, status
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (action_id) DO NOTHING
            """,
            (
                action_id,
                thread_id,
                schema_version,
                _jsonb(proposal),
                risk_level,
                STATUS_PENDING,
            ),
        )
        return cur.rowcount == 1


def find_by_action_id(
    conn: psycopg.Connection, action_id: str, *, for_update: bool = False
) -> dict | None:
    """按幂等键查一行；不存在返回 None。for_update=True 在事务内加行锁，消除 TOCTOU。"""
    sql = "SELECT * FROM audit_log WHERE action_id = %s"
    if for_update:
        sql += " FOR UPDATE"
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, (action_id,))
        return cur.fetchone()


def _apply_status_update(
    conn: psycopg.Connection,
    action_id: str,
    status: str,
    *,
    expected_status: str,
    result: str | None = None,
    approver: str | None = None,
    decision: Any = None,
    edit_diff: Any = None,
    target_before: Any = None,
    target_after: Any = None,
) -> bool:
    """带前置状态条件的原子状态更新；返回是否发生了状态变更。"""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            UPDATE audit_log
               SET status = %s,
                   result = COALESCE(%s, result),
                   approver = COALESCE(%s, approver),
                   decision = COALESCE(%s, decision),
                   edit_diff = COALESCE(%s, edit_diff),
                   target_before = COALESCE(%s, target_before),
                   target_after = COALESCE(%s, target_after),
                   updated_at = now()
              WHERE action_id = %s AND status = %s
             """,
            (
                status,
                result,
                approver,
                _jsonb(decision),
                _jsonb(edit_diff),
                _jsonb(target_before),
                _jsonb(target_after),
                action_id,
                expected_status,
            ),
        )
        return cur.rowcount == 1


def mark_executed(
    conn: psycopg.Connection,
    action_id: str,
    *,
    result: str | None = None,
    approver: str | None = None,
    decision: Any = None,
    edit_diff: Any = None,
    target_before: Any = None,
    target_after: Any = None,
) -> bool:
    """仅当当前状态为 pending 时置为 executed；返回是否发生了状态变更。

    `AND status = 'pending'` 让并发/重复 resume 只有一个调用方能成功，
    配合 UNIQUE(action_id) 与 GitHub 评论标记构成幂等。
    """
    return _apply_status_update(
        conn, action_id, STATUS_EXECUTED, expected_status=STATUS_PENDING,
        result=result, approver=approver, decision=decision, edit_diff=edit_diff,
        target_before=target_before, target_after=target_after,
    )


def mark_status(
    conn: psycopg.Connection,
    action_id: str,
    status: str,
    *,
    expected_status: str = STATUS_PENDING,
    result: str | None = None,
    approver: str | None = None,
    decision: Any = None,
    edit_diff: Any = None,
    target_before: Any = None,
    target_after: Any = None,
) -> bool:
    """pending → 终态更新（rejected / skipped / expired / failed）；默认仅作用于 pending 行。

    不允许把已 executed 的审计行改写成其他状态，避免并发 resume 造成审计与 GitHub 实际状态不一致。
    传入 `expected_status=STATUS_EXECUTED` 可在已 executed 行上回填 result。
    """
    return _apply_status_update(
        conn, action_id, status, expected_status=expected_status,
        result=result, approver=approver, decision=decision, edit_diff=edit_diff,
        target_before=target_before, target_after=target_after,
    )


def update_executed_result(
    conn: psycopg.Connection,
    action_id: str,
    *,
    result: str,
) -> bool:
    """占位为 executed 之后回填执行结果；仅作用于已 executed 行。"""
    return _apply_status_update(
        conn, action_id, STATUS_EXECUTED, expected_status=STATUS_EXECUTED, result=result
    )