"""default-deny action 注册表（自己写）。

提示（plan:32、48）：
- 只有登记过的 action 才能执行，未登记一律拒绝
- 每项包含：risk_level、参数白名单、前置条件检查、执行函数
- 第一版先只登记 add_issue_comment
"""
