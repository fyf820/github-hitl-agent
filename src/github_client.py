"""GitHub API 客户端：只读/写两个 httpx.Client，凭证只从服务端 .env 读。

提示（plan:28、31）：
- 只读 client 用 GITHUB_READ_PAT，给 Agent 读上下文；写 client 用 GITHUB_WRITE_PAT，
  只由 src/executor.py 在审批后调用
- 任何情况下都不打印 token / Authorization 头 / response.text
"""

import httpx

from .config import get_config
from .exceptions import GitHubAPIError

API_BASE = "https://api.github.com"
DEFAULT_TIMEOUT = 10.0


def _make_client(pat_key: str) -> httpx.Client:
    pat = get_config()[pat_key]
    if not pat:
        raise GitHubAPIError(0, f"{pat_key} is not set")
    return httpx.Client(
        base_url=API_BASE,
        headers={
            "Authorization": f"Bearer {pat}",
            "Accept": "application/vnd.github+json",
        },
        timeout=DEFAULT_TIMEOUT,
    )


def read_client() -> httpx.Client:
    """只读客户端：用 with read_client() as client: 保证连接关闭。"""
    return _make_client("GITHUB_READ_PAT")


def write_client() -> httpx.Client:
    """写客户端：仅由 src/executor.py 的审批后执行链路使用。"""
    return _make_client("GITHUB_WRITE_PAT")


def _get_json(client: httpx.Client, path: str) -> object:
    try:
        response = client.get(path)
    except httpx.HTTPError as exc:
        raise GitHubAPIError(0, f"GET failed: {type(exc).__name__}") from None
    if response.status_code != 200:
        raise GitHubAPIError(response.status_code, f"GET {path} failed")
    return response.json()


def get_issue(client: httpx.Client, repo: str, number: int) -> dict:
    return _get_json(client, f"/repos/{repo}/issues/{number}")


def list_issues(client: httpx.Client, repo: str, state: str = "open") -> list[dict]:
    return _get_json(client, f"/repos/{repo}/issues?state={state}")


def get_issue_comments(client: httpx.Client, repo: str, number: int) -> list[dict]:
    return _get_json(client, f"/repos/{repo}/issues/{number}/comments")


def get_pull_request(client: httpx.Client, repo: str, number: int) -> dict:
    return _get_json(client, f"/repos/{repo}/pulls/{number}")


def list_pull_requests(client: httpx.Client, repo: str, state: str = "open") -> list[dict]:
    return _get_json(client, f"/repos/{repo}/pulls?state={state}")


def get_workflow_runs(client: httpx.Client, repo: str) -> dict:
    return _get_json(client, f"/repos/{repo}/actions/runs")
