# LangGraph `interrupt()` 速读卡（原文 12 屏 → 5 条规则 + 代码）

原文：https://docs.langchain.com/oss/python/langgraph/interrupts

## ADHD 读法（别从头读）
1. **先读下面代码，再读 5 条规则**；原文只当字典，卡住时 `Ctrl+F` 跳到对应小节。
2. 一次只看 1 条规则 + 1 段代码，看完就在 `demo_interrupt.py` 里改一行跑一次。
3. 跳过的章节：多并行 interrupt、stream v2、tool 内 interrupt、subgraph、static breakpoint、Studio。第一版项目都用不到。

## 只记这 5 条
1. `interrupt(payload)` 暂停并把 payload 交给调用方；`Command(resume=val)` 里的 `val` 成为 `interrupt()` 的**返回值**。
2. 三件套：checkpointer + 同一个 `thread_id` + 节点内调用 `interrupt()`。payload 必须 JSON 可序列化。
3. **恢复时整个节点从头重跑**，不是从 `interrupt()` 那一行继续 → `interrupt()` 之前不能有非幂等副作用；长暂停后要重读外部状态（PR 可能已被别人合并）。
4. `interrupt()` 靠抛特殊异常实现暂停 → **不能用裸 `try/except` 包住它**；同一节点内 `interrupt()` 的次数和顺序必须固定，不能条件跳过、不能 `while True` 重试（改用条件边）。
5. 取值：v2 用 `result.interrupts` / `result.value`；默认 v1 用 `result["__interrupt__"]`。`Command(resume=...)` 是唯一能作为 `invoke()` 输入的 `Command`。

## 代码 1：最小闭环（最该先抄的一段）
```python
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

def approval_node(state):
    decision = interrupt({"question": "Approve?", "details": state})
    return {"decision": decision}

graph = (
    StateGraph(dict)
    .add_node("approval", approval_node)
    .add_edge(START, "approval")
    .add_edge("approval", END)
    .compile(checkpointer=InMemorySaver())
)
config = {"configurable": {"thread_id": "t1"}}

first = graph.invoke({"action": "comment"}, config)   # 暂停
print(first["__interrupt__"])                          # 展示给人的 payload

final = graph.invoke(Command(resume={"approved": True}), config)  # 恢复
print(final["decision"])                               # -> {'approved': True}
```

## 代码 2：类型化审批决策（本项目直接可用，需 langgraph>=1.2.12，本机 1.3.2 支持）
```python
from pydantic import BaseModel
from langgraph.types import Command, interrupt

class Decision(BaseModel):
    approved: bool
    note: str | None = None

def node(state):
    answer = interrupt({"question": "approve?"}, response_schema=Decision)
    return {"answer": answer}

# 恢复：answer 自动校验成 Decision 实例；非法输入抛 pydantic.ValidationError
# graph.invoke(Command(resume={"approved": True}), config)
```

## 代码 3：批准 / 驳回路由
```python
from typing import Literal
from langgraph.types import Command, interrupt

def approval_node(state) -> Command[Literal["proceed", "cancel"]]:
    approved = interrupt({"question": "Approve?", "details": state["action_details"]})
    return Command(goto="proceed" if approved else "cancel")
```

## 代码 4：人工改参（对应「改参数后批准」）
```python
def review_node(state):
    edited = interrupt({"instruction": "Review and edit", "content": state["generated_text"]})
    return {"generated_text": edited}

# graph.invoke(Command(resume="改过的评论内容"), config=config)
```

## 代码 5：规则对照（✅ 用左边，❌ 别写右边）
```python
# ✅ 先 interrupt，副作用放后面或拆到独立节点
def approval_node(state):
    decision = interrupt("Approve?")
    return {"decision": decision}

def execute_node(state):          # 唯一产生副作用的地方
    if state["decision"]:
        db.create_audit_log(...)  # 仍需 action_id 幂等
```
```python
# ❌ 裸 try/except 会吞掉暂停异常
try:
    interrupt("Approve?")
except Exception as e:
    print(e)
```
```python
# ❌ 条件跳过 / while 循环会打乱 resume 的按索引匹配
def node(state):
    name = interrupt("Name?")
    if state.get("needs_age"):
        age = interrupt("Age?")   # 重跑时顺序可能变
```
正确做法：一个节点只调一次 `interrupt()`，要重问就用条件边把节点再路由回来。

## 映射到本项目
- `approval_gate` 节点：第一行 `interrupt(proposal, response_schema=Decision)`，零副作用。
- `execute` 节点：独立节点做写操作，靠 `action_id` + 审计表 + 执行前复查目标状态保证幂等。
- 24 小时过期：外部 sweeper 用同一 `thread_id` 发 `Command(resume={"approved": False, "note": "expired"})`。
