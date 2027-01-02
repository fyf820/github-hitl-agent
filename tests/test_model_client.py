"""model_client 离线测试：百炼默认 provider + schema/策略校验 + 重试上限 2 次 + fail-closed。

不依赖真实 API key；所有模型输出均为假数据。
"""

import pytest
from pydantic import ValidationError

from src.config import get_config
from src.exceptions import ActionPreconditionError
from src.model_client import DEFAULT_BASE_URL, check_connectivity, get_chat_model, propose_with_model

REPO = get_config()["SANDBOX_REPO"]
ISSUES = [
    {"number": 1, "state": "open", "title": "fixture"},
    {"number": 2, "pull_request": {"url": "x"}, "state": "open", "title": "PR"},
]


class FakeResponse:
    status_code = 200

    def json(self):
        return ISSUES


class FakeClient:
    def get(self, path):
        assert path == f"/repos/{REPO}/issues?state=open"
        return FakeResponse()


class FakeRaw:
    def __init__(self, usage):
        self.usage_metadata = usage


class FakeRunnable:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def invoke(self, message):
        self.calls.append(message)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return {
            "raw": FakeRaw({"input_tokens": 100, "output_tokens": 50, "total_tokens": 150}),
            "parsed": out,
            "parsing_error": None,
        }


class FakeChatModel:
    def __init__(self, outputs):
        self.runnable = FakeRunnable(outputs)

    def with_structured_output(self, schema, include_raw=False):
        assert schema.__name__ == "AddCommentProposal"
        assert include_raw is True
        return self.runnable


def valid_proposal(**overrides):
    return {
        "action": "add_issue_comment",
        "repo": REPO,
        "target_id": 1,
        "params": {"body": "HITL verdict: 已检查"},
        "reason": "task",
        "schema_version": "v1.0",
        **overrides,
    }


def test_default_provider_is_dashscope(monkeypatch):
    monkeypatch.delenv("MODEL_PROVIDER", raising=False)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dummy-key-for-config-test")
    chat = get_chat_model()
    assert chat.__class__.__name__ == "ChatOpenAI"
    assert chat.openai_api_base.rstrip("/") == DEFAULT_BASE_URL
    assert chat.model_name == "qwen3.8-flash"


def test_missing_dashscope_key_fails_closed(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "dashscope")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(ActionPreconditionError, match="DASHSCOPE_API_KEY is not set"):
        get_chat_model()


def test_check_connectivity_reports_no_key(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "dashscope")
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(ActionPreconditionError, match="DASHSCOPE_API_KEY is not set"):
        check_connectivity()


def test_success_first_attempt_and_usage():
    model = FakeChatModel([valid_proposal()])
    proposal, meta = propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert proposal["target_id"] == 1
    assert meta["attempts"] == 1
    assert meta["retries"] == 0
    assert meta["usage"]["total_tokens"] == 150
    assert len(model.runnable.calls) == 1


def test_two_retries_then_success():
    bad_schema = {"action": "add_issue_comment", "repo": REPO, "target_id": 1, "params": {"unknown": 1}}
    bad_policy = valid_proposal(repo="evil/repo")
    model = FakeChatModel([bad_schema, bad_policy, valid_proposal()])
    proposal, meta = propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert proposal["params"]["body"] == "HITL verdict: 已检查"
    assert meta["attempts"] == 3
    assert meta["retries"] == 2
    assert meta["usage"]["total_tokens"] == 450  # 3 次调用累计
    assert "上一次输出未通过校验" in model.runnable.calls[2]


def test_fail_closed_after_two_retries():
    bad = valid_proposal(target_id=999)
    model = FakeChatModel([bad, bad, bad])
    with pytest.raises(ActionPreconditionError, match="failed after 3 attempts"):
        propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert len(model.runnable.calls) == 3


def test_model_exception_also_retries_and_fails_closed():
    model = FakeChatModel([ValidationError.from_exception_data("AddCommentProposal", [])] * 3)
    with pytest.raises(ActionPreconditionError, match="failed after 3 attempts"):
        propose_with_model("检查 issue", FakeClient(), REPO, model=model)


def test_body_prefix_normalized_server_side():
    proposal_dict = valid_proposal(params={"body": "已定位到候选 issue #1。"})
    model = FakeChatModel([proposal_dict])
    proposal, meta = propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert proposal["params"]["body"] == "HITL verdict: 已定位到候选 issue #1。"
    assert meta["attempts"] == 1


def test_timeout_retries_then_success():
    model = FakeChatModel([TimeoutError("timed out"), valid_proposal()])
    proposal, meta = propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert meta["attempts"] == 2
    assert proposal["target_id"] == 1


def test_raw_exception_text_never_reaches_model_or_cli():
    secret = "LEAK_MARKER_DO_NOT_SEND_12345"
    model = FakeChatModel([RuntimeError(f"request to https://x?key={secret} failed")] * 3)
    with pytest.raises(ActionPreconditionError) as exc_info:
        propose_with_model("检查 issue", FakeClient(), REPO, model=model)
    assert secret not in str(exc_info.value)
    assert all(secret not in msg for msg in model.runnable.calls)
