"""Pydantic 结构化提案（自己写）。

提示（plan:57）：
- 用 discriminated union 按 action 分型 params
- 模型只输出 {action, repo, target_id, params, reason, schema_version}
- risk_level / action_id / expires_at 由服务端生成，不在模型输出里
"""
from datetime import datetime
from typing import Literal, Annotated, Union
from pydantic import BaseModel, ConfigDict, Field

class AddCommentParams(BaseModel):
    body: str
    model_config = ConfigDict(extra="forbid")

class CommonProposal(BaseModel):
    repo: str
    target_id: int
    reason: str
    schema_version: Literal["v1.0"] = "v1.0"
    model_config = ConfigDict(extra="forbid")

class AddCommentProposal(CommonProposal):
    action: Literal["add_issue_comment"]
    params: AddCommentParams

class MergePRParams(BaseModel):
    merge_method: Literal["merge", "squash", "rebase"]
    model_config = ConfigDict(extra="forbid")

class MergePRProposal(CommonProposal):
    action: Literal["merge_pull_request"]
    params: MergePRParams

class IssueWriteParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["open", "closed"]


class IssueWriteProposal(CommonProposal):
    action: Literal["issue_write"]
    params: IssueWriteParams


Proposal = Annotated[
    Union[AddCommentProposal, MergePRProposal, IssueWriteProposal],
    Field(discriminator="action"),
]


class PendingAction(BaseModel):
    """服务端包装：模型提案 + 服务端生成的幂等键/定级/过期时间。"""
    model_config = ConfigDict(extra="forbid")
    proposal: Proposal
    risk_level: Literal["low", "medium", "high"]
    action_id: str
    expires_at: datetime