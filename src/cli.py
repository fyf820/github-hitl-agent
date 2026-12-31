"""CLI 审批入口：start 起流程并暂停，resume 用同一 thread_id 交回决策。

提示（plan:60）：用同一 thread_id 调用 graph.invoke(Command(resume=decision), config)
用法：
    py -3.12 -m src.cli start --task "检查 sandbox issue #1"
    py -3.12 -m src.cli resume --thread-id <tid> --choice approve
    py -3.12 -m src.cli resume --thread-id <tid> --choice reject --reason "CI 没过"
    py -3.12 -m src.cli resume --thread-id <tid> --choice approve_with_edits --body "改后正文"
"""

import argparse
import json
import sys
import uuid

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command

from .config import get_config
from .nodes import DATABASE_URL, build_graph


def _print_json(label: str, data) -> None:
    print(f"[{label}]")
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def cmd_start(args) -> None:
    proposal = {
        "action": "add_issue_comment",
        "repo": args.repo or get_config()["SANDBOX_REPO"],
        "target_id": args.target_id,
        "params": {"body": args.body},
        "reason": args.task,
        "schema_version": "v1.0",
    }
    thread_id = args.thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
        graph = build_graph(saver)
        out = graph.invoke({"task": args.task, "proposal": proposal}, config)

    if "__interrupt__" not in out:
        _print_json("未进入审批门（已直接结束）", out)
        return
    _print_json("审批等待", {"thread_id": thread_id, "payload": out["__interrupt__"][0].value})


def cmd_resume(args) -> None:
    decision = {"choice": args.choice}
    if args.choice == "reject":
        decision["reason"] = args.reason
    elif args.choice == "approve_with_edits":
        decision["params"] = {"body": args.body}
    if args.approver:
        decision["approver"] = args.approver

    config = {"configurable": {"thread_id": args.thread_id}}
    try:
        with PostgresSaver.from_conn_string(DATABASE_URL) as saver:
            graph = build_graph(saver)
            out = graph.invoke(Command(resume=decision), config)
    except Exception as exc:
        print(f"[失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)

    _print_json("结果", {"thread_id": args.thread_id, "decision": decision, "output": out})
    result = out.get("result", "") if isinstance(out, dict) else ""
    if isinstance(result, str) and result.startswith("failed:"):
        print(f"[失败] {result}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="HITL GitHub agent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="生成提案并在 approvalGate 暂停")
    p_start.add_argument("--task", required=True, help="任务描述，写入 proposal.reason")
    p_start.add_argument("--repo", default=None, help="默认取 .env 的 SANDBOX_REPO")
    p_start.add_argument("--target-id", type=int, default=1)
    p_start.add_argument("--body", default="HITL verdict: 已检查，建议合并")
    p_start.add_argument("--thread-id", default=None)
    p_start.set_defaults(func=cmd_start)

    p_resume = sub.add_parser("resume", help="按 thread_id 交回审批决策")
    p_resume.add_argument("--thread-id", required=True)
    p_resume.add_argument("--choice", required=True, choices=["approve", "reject", "approve_with_edits"])
    p_resume.add_argument("--reason", default="", help="reject 必填")
    p_resume.add_argument("--body", default=None, help="approve_with_edits 的新评论正文")
    p_resume.add_argument("--approver", default="", help="写入审计的审批人标识")
    p_resume.set_defaults(func=cmd_resume)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
