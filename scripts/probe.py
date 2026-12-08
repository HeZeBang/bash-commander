#!/usr/bin/env python3
"""Tiny stateful MCP client for verifying bash-commander over HTTPS.

Usage:
    MCP_URL=https://host/code MCP_TOKEN=$(cut -d= -f2 ~/.config/quick-pi-mcp/token.env) \
        python3 scripts/probe.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

URL = os.environ.get("MCP_URL", "https://zambar-magic.tailc129e3.ts.net/code")
TOKEN = os.environ.get("MCP_TOKEN", "")


def post(payload: dict, session: str | None = None, timeout: int = 20) -> tuple[list[dict], str | None]:
    args = [
        "curl", "-sS", "-N", "--noproxy", "*", "--max-time", str(timeout),
        "-D", "/tmp/mcp_headers.txt",
        "-H", f"Authorization: Bearer {TOKEN}",
        "-H", "Content-Type: application/json",
        "-H", "Accept: application/json, text/event-stream",
        "-d", json.dumps(payload),
    ]
    if session:
        args += ["-H", f"Mcp-Session-Id: {session}"]
    args.append(URL)
    out = subprocess.run(args, capture_output=True, text=True, timeout=timeout + 5).stdout
    messages = []
    for line in out.splitlines():
        if line.startswith("data: "):
            try:
                messages.append(json.loads(line[6:]))
            except json.JSONDecodeError:
                pass
    new_session = session
    for line in open("/tmp/mcp_headers.txt", encoding="utf-8", errors="replace").read().splitlines():
        if line.lower().startswith("mcp-session-id:"):
            new_session = line.split(":", 1)[1].strip()
    return messages, new_session


def call(payload: dict, session: str | None, want_id: int, timeout: int = 20) -> str:
    messages, session = post(payload, session, timeout)
    for message in messages:
        if message.get("id") == want_id:
            result = message.get("result", {})
            content = result.get("content") or []
            text = content[0]["text"] if content else json.dumps(result)
            return ("ERROR: " if result.get("isError") else "") + text
    return f"NO RESPONSE for id={want_id}: {messages}"


def main() -> int:
    messages, session = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "probe", "version": "0"}}})
    print("initialize:", [m.get("result", {}).get("serverInfo") for m in messages if m.get("id") == 1])
    print("session:", session)
    post({"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    names = call({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, session, 2)
    print("tools/list ok" if names.startswith("NO RESPONSE") is False else names)
    print("read:", call({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "bash-commander/README.md"}}}, session, 3)[:120].replace("\n", " | "))
    print("ls:", call({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ls", "arguments": {"path": "."}}}, session, 4)[:160].replace("\n", " | "))
    out = call({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "exec_command", "arguments": {"command": "while IFS= read -r line; do echo \"got:$line\"; done"}}}, session, 5)
    print("exec:", out.replace("\n", " | "))
    inner = out.split("session=")[1].split()[0] if "session=" in out else ""
    if inner:
        print("write_stdin:", call({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "write_stdin", "arguments": {"session_id": inner, "chars": "hey\n", "timeout_ms": 3000}}}, session, 6).replace("\n", " | "))
    print("outside_root:", call({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "/etc/passwd"}}}, session, 7))
    return 0


if __name__ == "__main__":
    sys.exit(main())
