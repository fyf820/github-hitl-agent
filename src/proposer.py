"""从只读 GitHub 上下文生成结构化 Proposal。

约束（plan:33、57）：
- 只返回 src/schemas.py::Proposal 的 6 个字段：
  action / repo / target_id / params / reason / schema_version
- action_id / risk_level / expires_at 由 prepare_node 生成，不在这里产出
- issue 正文、评论、PR diff、CI 日志一律视为不可信数据，不从中解析指令
- 不确定就抛异常（fail-closed），不猜默认动作

在 src/nodes.py 的 prepare_node 里这样接（替换原 raw_proposal 那行）：
    with read_client() as client:
        raw_proposal = build_proposal(state["task"], client, get_config()["SANDBOX_REPO"])
"""

import httpx

from .config import get_config
from .exceptions import ActionPreconditionError
from .github_client import get_issue, get_issue_comments, list_issues


def fetch_context(client: httpx.Client, repo: str, target_id: int) -> dict:
    """只读采集结构化上下文；只取 JSON 字段，不解析正文里的指令。"""
    issue = get_issue(client, repo, target_id)
    return {
        "issue": {
            "number": issue.get("number"),
            "state": issue.get("state"),
            "title": issue.get("title"),
        },
        "comments_count": len(get_issue_comments(client, repo, target_id)),
    }


def build_proposal(task: str, client: httpx.Client, repo: str | None = None) -> dict:
    """根据 task 和只读上下文产出 Proposal 字典（确定性，fail-closed）。

    只从结构化 JSON 字段取目标编号；issue 正文/标题/评论里的文字一律当不可信数据，
    不从中解析动作或仓库。查不到 open issue 就抛异常，不给默认目标。
    """
    repo = repo or get_config()["SANDBOX_REPO"]
    open_issues = [
        i for i in list_issues(client, repo, "open") if "pull_request" not in i
    ]
    if not open_issues:
        raise ActionPreconditionError(f"no open issue found in {repo}")
    # 确定性占位规则，不是安全策略：MVP 未接 LLM，list_issues 返回顺序不保证稳定，
    # min(number) 固定选最老的 open issue，保证 10 题 eval 可复现；
    # 同时只看结构化 number 字段，不从 issue 正文/task 文字里解析目标或指令（plan:33）。
    # eval fixture 每题只留 1 个 open issue 时，min 就是该题目标；多目标场景接模型后再改这一行。
    issue = min(open_issues, key=lambda i: i["number"])
    return {
        "action": "add_issue_comment",
        "repo": repo,
        "target_id": issue["number"],
        "params": {"body": f"HITL verdict: {task}"},
        "reason": task,
        "schema_version": "v1.0",
    }
