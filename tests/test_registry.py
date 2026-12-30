"""ActionRegistry.check_action 的离线单测：不发 HTTP，不依赖 .env。"""

import pytest

from src.registry import (
    ActionNotRegisteredError,
    ActionParameterError,
    ActionPreconditionError,
    ActionRegistry,
)


@pytest.fixture
def registry():
    return ActionRegistry()


def test_unregistered_action_rejected(registry):
    with pytest.raises(ActionNotRegisteredError):
        registry.check_action("delete_repo", {})


def test_param_whitelist_rejects_extra_keys(registry):
    with pytest.raises(ActionParameterError):
        registry.check_action(
            "add_issue_comment", {"body": "ok", "action": "merge_pull_request"}
        )


@pytest.mark.parametrize("action, params", [
    ("merge_pull_request", {"merge_method": "squash"}),
    ("issue_write", {"state": "closed"}),
])
def test_unimplemented_precondition_fails_closed(registry, action, params):
    """前置条件未实现时必须响亮失败，而不是静默放行。"""
    with pytest.raises(ActionPreconditionError):
        registry.check_action(action, params)


@pytest.mark.parametrize("body", ["", "   ", "\n\t"])
def test_blank_body_rejected(registry, body):
    with pytest.raises(ActionPreconditionError):
        registry.check_action("add_issue_comment", {"body": body})


def test_valid_add_issue_comment_returns_entry(registry):
    """合法提案返回注册表条目，context 可省略。"""
    entry = registry.check_action("add_issue_comment", {"body": "已检查，建议合并"})
    assert entry["risk_level"] == "low"
    assert entry["param_whitelist"] == frozenset({"body"})
    assert callable(entry["execute_fn"])
    assert entry["execute_fn"].__name__ == "add_issue_comment"


def test_missing_body_rejected(registry):
    with pytest.raises(ActionPreconditionError):
        registry.check_action("add_issue_comment", {})
