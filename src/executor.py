"""真实 GitHub 写执行器（自己写，第一版只做 add_issue_comment）。

提示（plan:25、61）：
- 写凭证只从服务端环境变量读取，不进模型上下文/日志/trace
- 评论正文附 <!-- hitl-action-id: <action_id> --> 作远端去重标记
"""
import httpx

from .config import get_config
from .exceptions import ActionExecutionError

def add_issue_comment(repo:str, target_id:int, params: dict, action_id: str) -> dict:
    """在 GitHub issue 上添加评论。"""
    # 从环境变量读取 GitHub Token
    config = get_config()
    if repo!=config["SANDBOX_REPO"]:
        raise ActionExecutionError(f"Repository '{repo}' does not match the configured repository.")
    github_token = config["GITHUB_WRITE_PAT"]
    if not github_token:
        raise ActionExecutionError("GitHub token is not set in environment variables.")
    # 构建评论正文，附加去重标记
    full_comment = f"{params['body']}\n\n<!-- hitl-action-id: {action_id} -->"

    # 调用 GitHub API 添加评论
    response = httpx.post(
        url=f"https://api.github.com/repos/{repo}/issues/{target_id}/comments",
        headers={"Authorization": f"Bearer {github_token}", "Accept": "application/vnd.github+json"},
        json={"body": full_comment},
        timeout=10.0
    )
    if response.status_code != 201:
        raise ActionExecutionError(f"Failed to add comment: {response.status_code}")
    return dict(id=response.json().get("id"), url=response.json().get("url"))