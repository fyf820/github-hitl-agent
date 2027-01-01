"""只读/写两个 httpx.Client 的配置与真实只读连通性验证（不打印/不泄漏 PAT）。"""

import pytest

from src.config import get_config
from src.exceptions import ActionExecutionError, GitHubAPIError
from src.executor import add_issue_comment
from src.github_client import (
    API_BASE,
    DEFAULT_TIMEOUT,
    get_issue,
    get_issue_comments,
    list_issues,
    read_client,
    write_client,
)

CONFIG = get_config()
SANDBOX_REPO = CONFIG["SANDBOX_REPO"]

pytestmark = pytest.mark.skipif(
    not CONFIG["GITHUB_READ_PAT"] or not SANDBOX_REPO,
    reason="read PAT / SANDBOX_REPO not set",
)


def test_two_clients_use_separate_pats_and_no_leak_in_repr():
    with read_client() as r, write_client() as w:
        assert str(r.base_url).rstrip("/") == API_BASE
        assert str(w.base_url).rstrip("/") == API_BASE
        assert r.timeout.connect == DEFAULT_TIMEOUT
        assert r.headers["Authorization"] == "Bearer " + CONFIG["GITHUB_READ_PAT"]
        assert w.headers["Authorization"] == "Bearer " + CONFIG["GITHUB_WRITE_PAT"]
        assert CONFIG["GITHUB_READ_PAT"] != CONFIG["GITHUB_WRITE_PAT"]
        assert CONFIG["GITHUB_READ_PAT"] not in repr(r)
        assert CONFIG["GITHUB_WRITE_PAT"] not in repr(w)


def test_read_client_fetches_sandbox_issue():
    with read_client() as client:
        issue = get_issue(client, SANDBOX_REPO, 1)
        issues = list_issues(client, SANDBOX_REPO)
        comments = get_issue_comments(client, SANDBOX_REPO, 1)
    assert issue["number"] == 1
    assert any(i["number"] == 1 for i in issues)
    assert isinstance(comments, list) and len(comments) >= 1


def test_read_client_404_error_has_no_token_or_body():
    with read_client() as client:
        with pytest.raises(GitHubAPIError) as excinfo:
            get_issue(client, SANDBOX_REPO, 999999)
    assert excinfo.value.status_code == 404
    assert CONFIG["GITHUB_READ_PAT"] not in str(excinfo.value)


def test_executor_still_guards_repo_before_write():
    with pytest.raises(ActionExecutionError, match="does not match"):
        add_issue_comment("evil/repo", 1, {"body": "no"}, "a-1")
