"""图节点 prepare / approval_gate / execute / report（自己写）。

从 demo_interrupt.py 迁移：
- interrupt() 必须是 approval_gate 第一行，之前零副作用
- execute 是唯一外部写节点；先写 pending 审计再调 GitHub
"""
