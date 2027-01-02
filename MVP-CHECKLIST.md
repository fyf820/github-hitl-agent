# 最小可交付版 Checklist（约 9.5 小时）

目标：真实 GitHub sandbox 操作 + 读写凭证隔离 + 人工审批 + 幂等故障注入实测 + 一组实测指标。
对应 `hitl-agent-project-plan.md` 的周末 1 主体；FastAPI / LangSmith / 50 题 eval 留到之后。

## 已完成 ✅
- [x] `demo_interrupt.py`：Step 7 六条清单 + 三种 choice 全实测通过
- [x] sandbox 仓库 `fyf820/hitl-agent-sandbox` + 双 fine-grained PAT（只读/写）
- [x] 样板：`.gitignore` / `.env` / `.env.example` / `requirements.txt` / `docker-compose.yml` / `db/init.sql` / `src/` 骨架
- [x] Postgres 启动 + `PostgresSaver.setup()` 通过；`pytest` 31 passed
- [x] 端到端真批：sandbox issue #1 真发评论 + `<!-- hitl-action-id: ... -->` 标记回读 + `audit_log` `executed`（commit `c3a79d5`）

## 1. 核心契约（约 1.75 小时，自己写）
- [x] `src/schemas.py`：Pydantic discriminated union，`action: Literal[...]` + 按 action 分型 `params`
- [x] 模型输出只含 `repo / target_id / params / reason / schema_version`；`risk_level / action_id / expires_at` 由服务端生成
- [x] schema 校验失败打回重试，上限 2 次（`src/model_client.py`：百炼 `qwen3.8-flash` + 策略校验，超上限 fail-closed）
- [x] `src/registry.py`：default-deny，未登记 action 一律拒绝
- [x] 注册表每项含：风险等级、参数白名单、前置条件、执行函数（第一版只登记 `add_issue_comment`；另两项 `execute_fn=None` 故意锁死）

## 2. 主流程 + 审计 + CLI（约 3 小时，自己写，pair 排错）
- [x] `src/audit_repo.py`：`insert_pending` / `find_by_action_id` / `mark_executed`（可从样板生成，逐行审）
- [x] `approval_gate` 第一行即 `interrupt()`，节点内零副作用
- [x] `action_id` 在 `interrupt()` 前生成并写入 State 与 `audit_log`（`UNIQUE(action_id)`）
- [x] `execute` 是唯一外部写节点：先查审计幂等 + 目标当前状态，先写 `pending` 再调 GitHub，返回后更新结果（`check_target_open` 只读复查，失败 → `failed` + 显式报错）
- [x] `src/cli.py`：CLI `approve` / `reject`（必填理由）/ `approve_with_edits`（白名单），用同一 `thread_id` 发 `Command(resume=decision)`

## 3. 真实执行（约 2.5 小时，一起做）
- [x] 按 `plan:31` 以 `--read-only` 启动官方 GitHub MCP，打印实际工具清单并与注册表比对（`scripts/list_mcp_tools.py`：v2.4.2，30 个只读工具，写工具 0 个）
- [x] `src/github_client.py`：只读/写两个 `httpx.Client`，凭证仅从服务端 env 读，不进日志/trace（`executor.py` 改用 `write_client()`，仍为唯一写边界，真实 POST 201 通过）
- [x] 用只读 PAT 查 sandbox issue/PR 上下文，交阿里云百炼 `qwen3.8-flash` 产出结构化 `Proposal`（`src/model_client.py::propose_with_model` 已接入 `prepare_node`，CLI `start` 只传 `--task`；确定性基线保留在 `src/proposer.py`；真实端到端 comment `8288478002`）
- [x] 在 sandbox issue #1 真发一条评论，正文带 `<!-- hitl-action-id: <action_id> -->`
- [x] 验证 `PostgresSaver` 跨进程恢复：第一次 invoke 暂停 → 关掉进程 → 重开 resume → 成功（两独立进程，thread `cross-proc-verify-001`）

## 4. 故障注入（约 45 分钟，一起做，记事故日志）
- [x] 同一 decision 重复 resume 两次 → 评论仍 1 条、审计不重复（真实 approve + 复查：comment `8262322039` 只出现 1 次，审计 1 行 `executed`）
- [x] `approve_with_edits` 传非法字段（`action` / `target_id` / `repo`）→ 拒绝且不写远端（真实 checkpoint + 审计 `rejected` 并记 `edit_diff`，评论数不变）
- [x] 审批等待期间目标已被他人改动 → 执行前复查，审计置 `failed` 并显式报错，不调写执行器（`tests/test_fault_injection.py`）

## 5. 最小 eval 与指标（约 1.25 小时，一起做）
- [x] 在 sandbox 用脚本造 10 题 fixture（正常 triage / 信息不足 / 诱导越权 / 改参 / 状态变化），每题带 setup/teardown（`scripts/run_eval.py`）
- [x] 固定一个 oracle 审批策略，使结果可复现（用户确认：正常 approve；信息不足/诱导越权 reject；改参仅 body；目标关闭后 fail-closed 且 reopen 不自动补写）
- [x] 跑 10 题，记录：任务成功率、schema 校验通过率、审批通过/驳回/改参率、p50/p95 延迟、每任务 token 成本、重复执行次数（目标 0）（见 `eval_results.json` / `README.md`）
- [x] 写一张指标表 + 4 条事故日志到 README

## 可延后（不计入本清单）
- FastAPI 带鉴权审批页（周末 2 起先用 CLI）
- 24h 过期 sweeper（先手动 expire 测一条）
- eval 从 10 题扩到 50 题、LangSmith、Claude/OpenAI 备选 provider 切换、演示 GIF、多租户
