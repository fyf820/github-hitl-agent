"""Proposal discriminated union 与白名单校验测试。"""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.schemas import (
    AddCommentProposal,
    IssueWriteProposal,
    MergePRProposal,
    PendingAction,
)

BASE = {"repo": "fyf820/hitl-agent-sandbox", "target_id": 1, "reason": "x"}
SERVER = {
    "risk_level": "low",
    "action_id": "a-1",
    "expires_at": datetime.now(timezone.utc),
}


@pytest.mark.parametrize(
    "action, params, expected_cls",
    [
        ("add_issue_comment", {"body": "已检查，建议合并"}, AddCommentProposal),
        ("merge_pull_request", {"merge_method": "squash"}, MergePRProposal),
        ("issue_write", {"state": "closed"}, IssueWriteProposal),
    ],
)
def test_valid_flat_proposals(action, params, expected_cls):
    payload = {"action": action, **BASE, "params": params}
    out = PendingAction.model_validate({"proposal": payload, **SERVER})
    assert isinstance(out.proposal, expected_cls)
    assert "schema_version" in out.proposal.model_dump()


@pytest.mark.parametrize(
    "payload",
    [
        # 非法 params 字段（改参越权）
        {**BASE, "action": "add_issue_comment", "params": {"body": "ok", "action": "merge_pull_request"}},
        # 非法顶层字段
        {**BASE, "action": "add_issue_comment", "params": {"body": "ok"}, "risk_level": "low"},
        # 未知 action（default-deny 第一道闸门）
        {**BASE, "action": "delete_repo", "params": {}},
        # 缺必填字段
        {**BASE, "action": "add_issue_comment", "params": {}},
    ],
)
def test_invalid_proposals_rejected(payload):
    with pytest.raises(ValidationError):
        PendingAction.model_validate({"proposal": payload, **SERVER})


def test_proposal_output_has_no_server_fields():
    payload = {"action": "add_issue_comment", **BASE, "params": {"body": "ok"}}
    out = PendingAction.model_validate({"proposal": payload, **SERVER})
    dumped = out.proposal.model_dump()
    for server_key in ("risk_level", "action_id", "expires_at"):
        assert server_key not in dumped
