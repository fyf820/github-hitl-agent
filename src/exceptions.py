"""action 执行链路的自定义异常（公共叶子模块，避免 registry 与 executor 循环导入）。"""


class ActionNotRegisteredError(Exception):
    """自定义异常：action 未注册。"""


class ActionExecutionError(Exception):
    """自定义异常：action 执行失败。"""


class ActionPreconditionError(Exception):
    """自定义异常：action 前置条件检查失败。"""


class ActionParameterError(Exception):
    """自定义异常：action 参数不符合白名单要求。"""
