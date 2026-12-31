"""以只读模式启动官方 GitHub MCP，通过 JSON-RPC tools/list 打印实际暴露的工具清单。

用法（在仓库根目录）：
    py -3.12 scripts/list_mcp_tools.py

只使用 GITHUB_READ_PAT（从 .env 读），绝不打印 token。
"""

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import get_config
from src.registry import ActionRegistry

IMAGE = "ghcr.io/github/github-mcp-server:latest"
TOOLSETS = "issues,pull_requests,actions,repos,context"

# 官方 MCP 中已知的写工具名；只读模式下应一个都不出现
KNOWN_WRITE_TOOLS = frozenset({
    "add_issue_comment",
    "create_issue",
    "update_issue",
    "issue_write",
    "create_pull_request",
    "update_pull_request",
    "merge_pull_request",
    "push_files",
    "create_or_update_file",
})


def _read_lines(proc, out: queue.Queue) -> None:
    for line in proc.stdout:
        out.put(line)
    out.put(None)


def _rpc(method: str, *, req_id: int | None = None, params: dict | None = None) -> str:
    msg = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        msg["id"] = req_id
    if params is not None:
        msg["params"] = params
    return json.dumps(msg, ensure_ascii=False) + "\n"


def main() -> int:
    token = get_config()["GITHUB_READ_PAT"]
    if not token:
        print("FAIL: .env 中 GITHUB_READ_PAT 为空")
        return 1

    env = os.environ.copy()
    env["GITHUB_PERSONAL_ACCESS_TOKEN"] = token
    cmd = [
        "docker", "run", "-i", "--rm",
        "-e", "GITHUB_PERSONAL_ACCESS_TOKEN",
        "-e", "GITHUB_READ_ONLY=1",
        "-e", f"GITHUB_TOOLSETS={TOOLSETS}",
        IMAGE,
    ]
    print(f"启动：readOnly=true, toolsets={TOOLSETS}")
    proc = subprocess.Popen(
        cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        bufsize=1, errors="replace",
    )
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=_read_lines, args=(proc, lines), daemon=True).start()

    try:
        assert proc.stdin is not None
        proc.stdin.write(_rpc(
            "initialize", req_id=1,
            params={
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "hitl-mcp-check", "version": "0.1"},
            },
        ))
        proc.stdin.write(_rpc("notifications/initialized"))
        proc.stdin.write(_rpc("tools/list", req_id=2))
        proc.stdin.flush()

        tools = None
        while True:
            try:
                line = lines.get(timeout=60)
            except queue.Empty:
                print("FAIL: 等待 tools/list 响应超时")
                return 1
            if line is None:
                print("FAIL: MCP 进程提前退出")
                return 1
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue  # 跳过服务器启动日志
            if msg.get("id") == 2:
                if "error" in msg:
                    print(f"FAIL: tools/list 返回错误: {msg['error']}")
                    return 1
                tools = msg.get("result", {}).get("tools", [])
                break
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    if tools is None:
        print("FAIL: 未拿到 tools/list")
        return 1

    names = sorted(t["name"] for t in tools)
    print(f"\n实际暴露工具数：{len(names)}")
    for name in names:
        print(f"  - {name}")

    leaked = sorted(set(names) & KNOWN_WRITE_TOOLS)
    registry_actions = sorted(ActionRegistry.ACTION_NAMES)
    print(f"\n注册表写动作（代码层执行，非 MCP）：{registry_actions}")
    if leaked:
        print(f"FAIL: 只读模式泄漏写工具：{leaked}")
        return 1
    print("PASS: 未暴露任何写工具，与 plan:31 只读要求一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
