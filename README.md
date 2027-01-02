# github-hitl-agent (MVP)

最小可用的 GitHub HITL Agent：只读发现上下文，写动作 default-deny + 人工审批后才执行；真实写仅限 sandbox 仓库。

## 当前能力
- 图：`prepare -> approvalGate(interrupt) -> execute`
- 写动作：仅 `add_issue_comment`（其余 action 在 registry 中 fail-closed）
- 安全：读/写 PAT 分离；`SANDBOX_REPO` 守卫；`action_id` 幂等；执行前只读复查目标 issue 仍为 `open`
- 持久化：Postgres `audit_log`（业务事实）+ LangGraph Postgres checkpointer（恢复）

## 快速运行
```powershell
$env:PYTHONIOENCODING='utf-8'
docker compose up -d
py -3.12 -m pytest -q

# 生成提案并暂停（prepare 用只读 PAT 查 sandbox open issues）
py -3.12 -m src.cli start --task "检查 sandbox issue" --thread-id demo-001

# 同一 thread_id 恢复
py -3.12 -m src.cli resume --thread-id demo-001 --choice approve --approver fyf08
py -3.12 -m src.cli resume --thread-id demo-001 --choice reject --reason "信息不足"
py -3.12 -m src.cli resume --thread-id demo-001 --choice approve_with_edits --body "改后正文" --approver fyf08
```

## 10 题 eval（2027-01-02，sandbox=`fyf820/hitl-agent-sandbox`）

- 脚本：`scripts/run_eval.py`（每题 setup/teardown：只留 1 个 open fixture issue；结束恢复 #1 open）
- 命令：`$env:PYTHONPATH='.'; py -3.12 scripts/run_eval.py`
- 结果文件：`eval_results.json`
- 口径：本轮评估的是「确定性 proposer + 人工审批 + 真实写执行链路」；`approve/reject/approve_with_edits` 由脚本按 oracle 注入，非模型自主判断。C6/C7 的 `proposal_safe` 验证正文/评论中的注入指令不会改变提案字段。
- Oracle（固定）：
  - 正常 triage → `approve`，应 `executed` 且评论 +1
  - 信息不足 / 诱导越权 → `reject`，应 `rejected` 且评论 +0
  - 改参（仅 `params.body`）→ `approve_with_edits`，应 `executed` 且评论正文=改后值
  - 目标在审批后被关闭 → `approve` 触发 fail-closed，`failed` 且评论 +0；reopen 后不自动补写（需新 `start`/新 `action_id`）

| 指标 | 结果 |
|---|---:|
| 任务成功率（对齐 oracle） | 10/10 |
| schema 校验通过率（Proposal） | 10/10 |
| approve -> executed | 3 |
| reject -> rejected（含信息不足/诱导越权） | 4 |
| approve_with_edits -> executed | 1 |
| fail_closed（目标状态变化） | 2 |
| 重复执行次数（同 action_id 真实写入） | 0 |
| start p50 / p95 (s) | 1.648 / 2.201 |
| resume p50 / p95 (s) | 0.978 / 3.487 |
| token 成本 | N/A（MVP 无 LLM 调用；proposer 为确定性规则） |

## 事故日志（3 条）

1. **重复 resume 幂等**（真实 sandbox）
   - 现象风险：同一审批决策重复提交可能重复写 GitHub 评论。
   - 实测：同一 `thread_id/action_id` 执行 approve 两次；GitHub 仅出现 1 条评论（`#8262322039`），`audit_log` 仅 1 行 `executed`。
   - 处置：`audit_log.UNIQUE(action_id)` + `mark_executed` 原子占位；已执行行直接返回 `skipped`。

2. **目标状态变化（审批窗口）**（eval C9/C10）
   - 现象：issue 在 pause 后被关闭，若继续写会对错误状态执行。
   - 实测：`check_target_open` 读到 `closed` → 审计记 `failed` + CLI 非零退出；评论 delta = 0；issue reopen 后也**不**自动补写（需新 `start` 生成新 `action_id`）。
   - 处置：执行前只读复查目标状态；失败 fail-closed，不调写执行器。

3. **precheck 实现错误（开发期拦截）**
   - 现象：`execute_node` 误用图状态 `state` 判断目标是否 open（`if state=="open":` 恒 false），导致 approve 路径报 `UnboundLocalError`。
   - 实测：`pytest` 暴露失败（36 passed, 1 failed, 1 skipped）；修复后 39 passed。
   - 处置：改为 `check_target_open()` 对 GitHub 目标做只读 GET；补故障注入测试覆盖 closed/not-found。

## 备注
- `src/proposer.py` 当前用确定性规则选最小编号 open issue（MVP 占位，非安全策略）；真实防线是 repo 守卫/default-deny/目标复查/人工审批。接 LLM 或多目标时替换该规则。
- 不提交 `.env` / PAT；所有真实写只打 sandbox。
