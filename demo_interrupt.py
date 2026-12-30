"""
单文件练习：LangGraph HITL —— interrupt() / Command(resume=...)
============================================================
目标（限时 90 分钟，约 60–80 行代码）：
  1. 跑通「暂停 -> 人工批准/驳回/改参 -> 恢复执行」
  2. 亲手验证「恢复时节点从头重跑」，并把所有副作用隔离在 execute 节点
  3. 用 action_id 挡住「同一决策重复 resume 两次」造成的重复写入

约束：不开 Docker、不接 GitHub MCP、不连 Postgres、不让 AI 写核心逻辑。
      用假 dict 冒充 GitHub；checkpointer 用 MemorySaver（仅内存，重启即丢，本阶段够用）。

 ===================== 参考资料（只留 4 条，其余见项目 plan） =====================
 [必读] LangGraph Interrupts（interrupt / Command(resume=...) / 重跑语义）
        https://docs.langchain.com/oss/python/langgraph/interrupts
 [查用] LangGraph Persistence（checkpointer、thread_id、get_state）
        https://docs.langchain.com/oss/python/langgraph/persistence
 [课程] LangChain Academy（免费实操）
        https://academy.langchain.com/
 [设计] Anthropic《Building Effective AI Agents》
        https://www.anthropic.com/engineering/building-effective-agents

 ===================== 验收标准（全过再搭项目 skeleton） =====================
 [ ] 能说清「为什么 interrupt() 之前不能有副作用代码」
 [ ] approve / reject / approve_with_edits 三种决策都跑通
 [ ] 用同一个决策 resume 两次，execute 只写一条记录（无重复）
 [ ] 能白板画出 prepare -> approval_gate -> execute 的状态流
"""

import importlib.metadata
import uuid
from typing import TypedDict
from langgraph.types import interrupt
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

# =====================================================================
# Step 0：环境确认（已写好，直接运行本文件即可看到输出）
# ---------------------------------------------------------------------
# 安装：pip install "langgraph>=0.3"
# 不需要：langchain、MCP、Postgres、Docker、.env
# 运行：python demo_interrupt.py
# =====================================================================
def step0_check() -> None:
    try:
        version = importlib.metadata.version("langgraph")
        print(f"[Step 0] langgraph {version} ready -> start Step 1")
    except importlib.metadata.PackageNotFoundError:
        print('[Step 0] langgraph not installed -> pip install "langgraph>=0.3"')


# =====================================================================
# Step 1：定义图状态 State
# ---------------------------------------------------------------------
# 需要的字段（用 TypedDict 或 Pydantic BaseModel 均可，先用 TypedDict 最省事）：
#   task: str               # 任务描述，例如 "给 PR #1 发评论"
#   action_id: str          # 幂等键，必须在 interrupt 之前生成
#   proposal: dict          # {action, target_id, params, reason}
#   decision: dict | None   # 人工决策，从 interrupt() 的返回值拿到
#   audit_log: list[dict]   # 模拟 Postgres 审计表（防止重复执行）
#   result: str             # 执行结果说明
#
# 提示：from typing import TypedDict
# 思考：为什么 action_id 要放在 State 里而不是在 execute 里临时生成？
# =====================================================================

class State(TypedDict):
    task:str
    action_id:str
    proposal:dict
    decision:dict|None
    audit_log:list[dict]
    result:str


# =====================================================================
# Step 2：假 GitHub（模拟外部状态）
# ---------------------------------------------------------------------
# 用一个模块级 dict 冒充远端，例如：
#   FAKE_GITHUB = {"comments": [], "prs": {"1": {"merged": False, "ci": "green"}}}
# 后面 execute 节点只改这个 dict，不发任何真实网络请求。
# =====================================================================

FAKE_GITHUB = {"comments": [], "prs": {"1": {"merged": False, "ci": "green"}}}
ALLOWED_EDIT_FIELDS = {"body"}

# =====================================================================
# Step 3：prepare 节点（无外部副作用，只做准备）
# ---------------------------------------------------------------------
# 做三件事：
#   1. action_id = str(uuid.uuid4())   # uuid 已在顶部导入
#   2. 组装 proposal = {"action": "add_issue_comment", "target_id": 1,
#                       "params": {"body": "已检查，建议合并"}, "reason": "..."}
#   3. 返回要更新的 State 字段（LangGraph 节点返回 dict 即可合并进 State）
#
# 提示：真实项目里本节点会调用只读 MCP 查 diff/CI，本练习先跳过。
# 注意：此节点在（任何）resume 时也可能重跑，所以不要在这里写外部状态。
# =====================================================================


def prepare_node(state):
    action_id = str(uuid.uuid4())
    proposal={"action": "add_issue_comment", "target_id": 1,"params": {"body": "已检查，建议合并"}, "reason": "..."}
    return {"proposal":proposal,"action_id":action_id}

# =====================================================================
# Step 4：approval_gate 节点（本练习的核心）
# ---------------------------------------------------------------------
# 需要的导入：
#   from langgraph.types import interrupt
#
# 关键约束（务必亲手体会）：
#   - interrupt({...}) 必须是本节点的第一行，之前不能有任何副作用
#   - 恢复时本节点从头重跑，interrupt() 会「返回」resume 传入的值：
#       decision = interrupt({
#           "action_id": state["action_id"],
#           "proposal": state["proposal"],
#           "ui_hint": "approve / reject / approve_with_edits",
#       })
#   - 把 decision 写入 State 返回，供 execute 使用
#
# 验证方法：在 interrupt() 前后各 print 一行，观察恢复时两行是否都重新打印。
# =====================================================================

def approval_gate_node(state):
    decision=interrupt({
        "action_id": state["action_id"],
         "proposal": state["proposal"],
         "ui_hint": "approve / reject / approve_with_edits",
         })
    return {"decision":decision}

# =====================================================================
# Step 5：execute 节点（唯一允许产生外部副作用的节点）
# ---------------------------------------------------------------------
# 按顺序实现：
#   1. 读 decision = state["decision"]
#   2. 若 decision["choice"] == "reject"：记录驳回理由，不写 FAKE_GITHUB，返回
#   3. 若 approve_with_edits：只允许改白名单字段（本例只有 params.body），
#      非法字段直接拒绝；改参后把新 body 用于写入（真实项目还要重跑 Pydantic 校验）
#   4. 幂等检查（三选二即可，建议都写）：
#      a) action_id 是否已在 state["audit_log"] 中 -> 在则跳过
#      b) FAKE_GITHUB["comments"] 中是否已有带该 action_id 的标记 -> 在则跳过
#   5. 写入 FAKE_GITHUB["comments"]，并把一条审计记录追加到 audit_log
#
# 提示：评论正文里可附标记 `<!-- action-id: {action_id} -->` 作为远端去重依据。
# 思考：为什么「先写审计表的待执行记录，再调 GitHub」比反过来更安全？
# =====================================================================

def execute_node(state):
    decision=state["decision"]
    action_id=state["action_id"]
    audit_log=state.get("audit_log",[])
    if decision["choice"] == "reject":
        if any(record.get("action_id") == action_id and record.get("status") == "rejected" for record in audit_log):
            return {"result":"skipped: already rejected (audit_log)",
                    "audit_log":audit_log}
        if any(f"<!-- action-id: {action_id} -->" in comment for comment in FAKE_GITHUB["comments"]):
            return {"result":"skipped: already rejected (FAKE_GITHUB)",
                    "audit_log":audit_log}        
        reason=decision.get("reason","无理由")
        record={"action_id":action_id,
                "choice":"reject",
                "status":"rejected",
                "reason":reason}
        return {"result":f"rejected: {reason}",
                "audit_log":audit_log+[record]}
    if decision["choice"] == "approve_with_edits":
         edited_params=decision.get("params",{})
         if not isinstance(edited_params, dict):
               return {"result":"rejected invalid params: not a dict",
                       "audit_log":audit_log+[{"action_id":action_id,
                                                "choice":"approve_with_edits",
                                                "status":"rejected",
                                                "reason":"not a dict"}]}
         if "body" not in edited_params:
               return {"result":"rejected invalid params: missing 'body'",
                       "audit_log":audit_log+[{"action_id":action_id,
                                                "choice":"approve_with_edits",
                                                "status":"rejected",
                                                "reason":"missing 'body'"}]}
         if not set(edited_params.keys()).issubset(ALLOWED_EDIT_FIELDS):
               return {"result":"rejected invalid params: contains disallowed fields",
                       "audit_log":audit_log+[{"action_id":action_id,
                                                "choice":"approve_with_edits",
                                                "status":"rejected",
                                                "reason":"contains disallowed fields"}]}
         new_body=edited_params["body"]
         if any(record.get("action_id") == action_id and record.get("status") == "executed" for record in audit_log):
             return {"result":"skipped: already executed (audit_log)",
                     "audit_log":audit_log}
         if any(f"<!-- action-id: {action_id} -->" in comment for comment in FAKE_GITHUB["comments"]):
             return {"result":"skipped: already executed (FAKE_GITHUB)",
                     "audit_log":audit_log}
         FAKE_GITHUB["comments"].append(f"{new_body} <!-- action-id: {action_id} -->") 
         record={"action_id":action_id,
                   "choice":"approve_with_edits",
                     "status":"executed",
                     "params":edited_params}
         return {"result":f"approved with edits: {new_body}",
                 "audit_log":audit_log+[record]}
    if decision["choice"] == "approve":
         if any(record.get("action_id") == action_id and record.get("status") == "executed" for record in audit_log):
             return {"result":"skipped: already executed (audit_log)",
                     "audit_log":audit_log}
         if any(f"<!-- action-id: {action_id} -->" in comment for comment in FAKE_GITHUB["comments"]):
             return {"result":"skipped: already executed (FAKE_GITHUB)",
                     "audit_log":audit_log}
         FAKE_GITHUB["comments"].append(f"{state['proposal']['params']['body']} <!-- action-id: {action_id} -->")
         record={"action_id":action_id,
                   "choice":"approve",
                     "status":"executed",
                     "params":state['proposal']['params']}
         return {"result":f"approved: {state['proposal']['params']['body']}",
                 "audit_log":audit_log+[record]}
    else:
        return {"result":"rejected: unknown choice",
                "audit_log":audit_log+[{"action_id":action_id,
                                         "choice":decision["choice"],
                                         "status":"rejected",
                                         "reason":"unknown choice"}]}
   #  if decision["choice"] == "approve_with_edits":
   #      edited = interrupt({"instruction": "Approve and edit",  "params": {"body": "审批人改过的评论"}})
   #      return {"result": edited}
    
    
# =====================================================================
# Step 6：组装图并运行
# ---------------------------------------------------------------------
# 需要的导入：
#   from langgraph.graph import StateGraph, START, END
#   from langgraph.checkpoint.memory import MemorySaver
#   from langgraph.types import Command
#
# 组装：
#   builder = StateGraph(State)
#   builder.add_node("prepare", prepare)
#   builder.add_node("approval_gate", approval_gate)
#   builder.add_node("execute", execute)
#   builder.add_edge(START, "prepare")
#   builder.add_edge("prepare", "approval_gate")
#   builder.add_edge("approval_gate", "execute")
#   builder.add_edge("execute", END)
#   graph = builder.compile(checkpointer=MemorySaver())
#
# 运行三次（每次换一个新 thread_id，或执行完后再启动新任务）：
#   config = {"configurable": {"thread_id": "t1"}}
#   out = graph.invoke({"task": "给 PR #1 发评论"}, config)
#   print(out["__interrupt__"])   # 暂停点：拿到展示给人的提案
#
#   out = graph.invoke(
#       Command(resume={"choice": "approve_with_edits",
#                       "params": {"body": "审批人改过的评论"}}),
#       config,
#   )
#   print(out["result"], FAKE_GITHUB["comments"])
#
#   # 故障注入：用同一个 config 再 resume 一次 -> 应跳过，评论仍只有 1 条
# =====================================================================

graph=(
    StateGraph(State)
    .add_node("prepare",prepare_node)
    .add_node("approvalGate",approval_gate_node)
    .add_node("execute",execute_node)
    .add_edge(START,"prepare")
    .add_edge("prepare","approvalGate")
    .add_edge("approvalGate","execute")
    .add_edge("execute",END)
    .compile(checkpointer=MemorySaver())
    )

t1={"configurable":{"thread_id":"1"}}
t2={"configurable":{"thread_id":"2"}}
t3={"configurable":{"thread_id":"3"}}

interrupted_result1=graph.invoke({"task": "给 PR #1 发评论"},t1)
print(interrupted_result1["__interrupt__"])
interrupted_result1=graph.invoke(Command(resume={"choice": "approve_with_edits",
                       "params": {"body": "审批人改过的评论"}}),t1)
print(interrupted_result1["result"],interrupted_result1["audit_log"], FAKE_GITHUB["comments"])

interrupted_result2=graph.invoke({"task": "给 PR #2 发评论"},t2)
print(interrupted_result2["__interrupt__"])
interrupted_result2=graph.invoke(Command(resume={"choice": "approve_with_edits",
                       "params": {"body": "审批人改过的评论2"}}),t2)
print(interrupted_result2["result"],interrupted_result2["audit_log"], FAKE_GITHUB["comments"])

interrupted_result3=graph.invoke({"task": "给 PR #3 发评论"},t3)
print(interrupted_result3["__interrupt__"])
interrupted_result3=graph.invoke(Command(resume={"choice": "approve_with_edits",
                       "params": {"body": "审批人改过的评论3"}}),t3)
print(interrupted_result3["result"],interrupted_result3["audit_log"], FAKE_GITHUB["comments"])

# =====================================================================
# Step 7：故障注入自测清单（自己制造故障、自己修，记成「事故日志」）
# ---------------------------------------------------------------------
# [X] 同一 decision 连续 resume 两次 -> comments 长度仍为 1
# [X] reject 带理由 -> comments 长度不变，审计里能看到驳回理由
# [X] approve_with_edits 传非法字段（如 {"action": "merge_pull_request"}）-> 拒绝
# [X] 新开一个 thread_id="t2" -> action_id 与 t1 不同，互不影响
# [X] 用 graph.get_state(config) 查看 checkpoint 中保存了哪些字段
# [X] 把 interrupt() 挪到某段代码之后，观察恢复时那段代码是否重跑出副作用
#
# 完成本文件后，再进入项目 skeleton：目录结构、Docker Compose、Postgres 审计表、
# 只读 MCP、FastAPI 审批页（这些可让 AI 生成样板，你逐行审）。
# =====================================================================

before=len(FAKE_GITHUB["comments"])
duplicate=execute_node(interrupted_result1)
print(duplicate["result"],before,len(FAKE_GITHUB["comments"]),duplicate["audit_log"])

t_reject = {"configurable": {"thread_id": "reject"}}
graph.invoke({"task": "给 PR #4 发评论"}, t_reject)
out = graph.invoke(Command(resume={"choice": "reject", "reason": "CI 没过"}), t_reject)
print(out["result"], out["audit_log"], len(FAKE_GITHUB["comments"]))

t_bad = {"configurable": {"thread_id": "bad"}}
graph.invoke({"task": "给 PR #5 发评论"}, t_bad)
before = len(FAKE_GITHUB["comments"])
out = graph.invoke(
    Command(resume={"choice": "approve_with_edits",
                    "params": {"body": "ok", "action": "merge_pull_request"}}),
    t_bad,
)
print(out["result"], before, len(FAKE_GITHUB["comments"]), out["audit_log"])

a1 = graph.get_state(t1).values["action_id"]
a2 = graph.get_state(t2).values["action_id"]
print(a1 != a2, a1, a2)

print(graph.get_state(t1).values.keys())
print([(s.next, list(s.values.keys())) for s in graph.get_state_history(t1)])

t_approve = {"configurable": {"thread_id": "approve"}}
graph.invoke({"task": "给 PR #6 发评论"}, t_approve)
out = graph.invoke(Command(resume={"choice": "approve"}), t_approve)
print(out["result"], out["audit_log"], len(FAKE_GITHUB["comments"]))

# t_boom= {"configurable": {"thread_id": "boom"}}
# graph.invoke({"task": "给 PR #7 发评论"}, t_boom)
# # 故意在 interrupt() 之后加副作用
# print("Before interrupt side effect",len(SIDE_EFFECTS),len(SIDE_EFFECTS)-before)
# out = graph.invoke(Command(resume={"choice": "approve"}), t_boom)
# print(out["result"], out["audit_log"], len(FAKE_GITHUB["comments"]), len(SIDE_EFFECTS),len(SIDE_EFFECTS)-before)

if __name__ == "__main__":
    step0_check()
