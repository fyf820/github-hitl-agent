"""真实 GitHub 写执行器（自己写，第一版只做 add_issue_comment）。

提示（plan:25、61）：
- 写凭证只从服务端环境变量读取，不进模型上下文/日志/trace
- 评论正文附 <!-- hitl-action-id: <action_id> --> 作远端去重标记
"""
