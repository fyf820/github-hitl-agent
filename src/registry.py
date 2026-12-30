"""default-deny action 注册表（自己写）。

提示（plan:32、48）：
- 只有登记过的 action 才能执行，未登记一律拒绝
- 每项包含：risk_level、参数白名单、前置条件检查、执行函数
- 第一版先只登记 add_issue_comment
"""


from typing import Any, Mapping

from .exceptions import (  # noqa: F401  从本模块重新导出，兼容现有 import
    ActionExecutionError,
    ActionNotRegisteredError,
    ActionParameterError,
    ActionPreconditionError,
)
from .executor import add_issue_comment  # noqa: F401  从本模块重新导出，兼容现有 import


class ActionRegistry:
    """服务端写死的 action 注册表；default-deny，未登记一律拒绝。"""

    ACTION_NAMES = {
        "add_issue_comment": {
            "risk_level": "low",
            "param_whitelist": frozenset({"body"}),
            "precondition_check": lambda params, context: bool(params.get("body", "").strip()),  # 检查 body 是否非空
            "execute_fn": add_issue_comment
        },
        "merge_pull_request": {
            "risk_level": "high",
            "param_whitelist": frozenset({"merge_method"}),
            "precondition_check": None,
            "execute_fn": None
        },
        "issue_write": {
            "risk_level": "medium",
            "param_whitelist": frozenset({"state"}),
            "precondition_check": None,
            "execute_fn": None
        }
    }

    def __init__(self):
        # 浅拷贝内层 dict，避免一个实例改动影响常量表和其他实例
        self._registry = {name: dict(entry) for name, entry in self.ACTION_NAMES.items()}

    def check_action(
        self, action_name: str, params: Mapping[str, Any], context: Any = None
    ) -> dict:
        """按顺序校验：已登记 → 参数白名单 → 前置条件；通过则返回条目。"""
        action = self.get_action(action_name)
        if action is None:
            raise ActionNotRegisteredError(f"Action '{action_name}' is not registered.")
        if params.keys() - action["param_whitelist"]:
            raise ActionParameterError(
                f"Parameters {params.keys()} are not allowed for action '{action_name}'."
            )
        if action["precondition_check"] is None or not action["precondition_check"](
            params, context
        ):
            raise ActionPreconditionError(
                f"Precondition check failed for action '{action_name}'."
            )
        return action

    def get_action(self, action_name: str) -> dict | None:
        """获取已注册的 action 信息。"""
        return self._registry.get(action_name)

    def is_registered(self, action_name: str) -> bool:
        """检查 action 是否已注册。"""
        return action_name in self._registry