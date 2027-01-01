"""真实 GitHub 写执行器（自己写，第一版只做 add_issue_comment）。

提示（plan:25、61）：
- 写凭证只从服务端环境变量读取，不进模型上下文/日志/trace
- 评论正文附 <!-- hitl-action-id: <action_id> --> 作远端去重标记
"""

import httpx

from .config import get_config
from .exceptions import ActionExecutionError
from .github_client import write_client


def add_issue_comment(repo: str, target_id: int, params: dict, action_id: str) -> dict:
    """在 GitHub issue 上添加评论。"""
    config = get_config()
    if repo != config["SANDBOX_REPO"]:
        raise ActionExecutionError(f"Repository '{repo}' does not match the configured repository.")
    if not config["GITHUB_WRITE_PAT"]:
        raise ActionExecutionError("GitHub token is not set in environment variables.")
    full_comment = f"{params['body']}\n\n<!-- hitl-action-id: {action_id} -->"

    try:
        with write_client() as client:
            response = client.post(
                f"/repos/{repo}/issues/{target_id}/comments",
                json={"body": full_comment},
            )
    except httpx.HTTPError as exc:
        raise ActionExecutionError(f"Failed to add comment: {type(exc).__name__}") from None
    if response.status_code != 201:
        raise ActionExecutionError(f"Failed to add comment: {response.status_code}")
    data = response.json()
    return dict(id=data.get("id"), url=data.get("url"))
