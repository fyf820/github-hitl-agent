"""action 执行链路的自定义异常（公共叶子模块，避免 registry 与 executor 循环导入）。"""


class ActionNotRegisteredError(Exception):
    """自定义异常：action 未注册。"""


class ActionExecutionError(Exception):
    """自定义异常：action 执行失败。"""


class ActionPreconditionError(Exception):
    """自定义异常：action 前置条件检查失败。"""


class ActionParameterError(Exception):
    """自定义异常：action 参数不符合白名单要求。"""


class GitHubAPIError(Exception):
    """GitHub API 返回非预期状态；只带 status_code，不带请求头/响应正文，避免凭证进日志。"""

    def __init__(self, status_code: int, message: str = "GitHub API error"):
        self.status_code = status_code
        super().__init__(f"{message}: HTTP {status_code}")
