"""只读连通性测试：确认 PAT 能访问 sandbox 仓库（不发任何写请求）。

运行前把真实值写进本地 .env；未配置时自动跳过。
"""

import os
import httpx
import pytest
from dotenv import load_dotenv

load_dotenv()

READ_PAT = os.getenv("GITHUB_READ_PAT", "")
WRITE_PAT = os.getenv("GITHUB_WRITE_PAT", "")
REPO = os.getenv("SANDBOX_REPO", "")

pytestmark = pytest.mark.skipif(
    not (READ_PAT and REPO), reason="set GITHUB_READ_PAT and SANDBOX_REPO in .env"
)

HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def test_read_pat_can_list_repo_issues_and_pulls():
    with httpx.Client(base_url="https://api.github.com", headers=HEADERS, timeout=15) as client:
        client.headers["Authorization"] = f"Bearer {READ_PAT}"
        for path in (f"/repos/{REPO}", f"/repos/{REPO}/issues", f"/repos/{REPO}/pulls"):
            resp = client.get(path)
            assert resp.status_code == 200, f"{path} -> {resp.status_code}"


def test_write_pat_can_authenticate_if_configured():
    if not WRITE_PAT:
        pytest.skip("GITHUB_WRITE_PAT not set")
    with httpx.Client(base_url="https://api.github.com", headers=HEADERS, timeout=15) as client:
        client.headers["Authorization"] = f"Bearer {WRITE_PAT}"
        resp = client.get(f"/repos/{REPO}")
        assert resp.status_code == 200, f"/repos/{REPO} -> {resp.status_code}"
