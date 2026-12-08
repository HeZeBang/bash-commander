#!/usr/bin/env python3
"""bash-commander: a small, pi-style MCP tool server.

Speaks line-delimited JSON-RPC on stdio (the transport supergateway wraps). All
paths resolve against one configured root; there is no way for the model to
widen that boundary.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any, Callable

from config import Config, ToolError, load_config
from tools import editops, fs, search, shell, view

VERSION = "0.1.0"
PROTOCOL = "2025-06-18"

Handler = Callable[..., str]


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    schema["additionalProperties"] = False
    return schema


S = {
    "path": {"type": "string", "description": "Path relative to the root (absolute paths must stay inside it)."},
    "offset": {"type": "integer", "description": "First line to read, 0-based.", "default": 0},
    "limit": {"type": "integer", "description": "Maximum number of lines to read."},
    "content": {"type": "string", "description": "Full file content."},
    "old_string": {"type": "string", "description": "Exact text to replace; must match whitespace."},
    "new_string": {"type": "string", "description": "Replacement text; empty string deletes."},
    "replace_all": {"type": "boolean", "default": False},
    "pattern": {"type": "string", "description": "ripgrep/fd pattern."},
    "glob": {"type": "string", "description": "Optional ripgrep --glob filter, e.g. '*.py'."},
    "max_matches": {"type": "integer", "description": "Cap on reported matches."},
    "files_only": {"type": "boolean", "default": False},
    "command": {"type": "string", "description": "Shell command; runs with cwd = root."},
    "timeout": {"type": "number", "description": "Seconds before the command is killed."},
    "session_id": {"type": "string", "description": "Session returned by exec_command."},
    "chars": {"type": "string", "description": "Input to send; empty string polls. Ctrl-C accepts the literal \\u0003 or ^C."},
    "timeout_ms": {"type": "integer", "default": 10000},
    "max_output_bytes": {"type": "integer"},
    "patch": {"type": "string", "description": "Codex-style patch: '*** Begin Patch' ... '*** End Patch'."},
    "line": {"type": "integer", "description": "Line number to centre the block on."},
    "symbol": {"type": "string", "description": "Symbol name to locate instead of a line."},
}

REGISTRY: list[tuple[str, str, dict[str, Any], Handler]] = [
    ("read", "Read a text file with line numbers. Use before editing. Output is truncated; continue with offset.", _schema({"path": S["path"], "offset": S["offset"], "limit": S["limit"]}, ["path"]), fs.read),
    ("write", "Write a whole file, creating parent directories. Prefer edit/apply_patch for changes.", _schema({"path": S["path"], "content": S["content"]}, ["path", "content"]), fs.write),
    ("edit", "Replace exact text in one file. Fails when the match is missing or not unique; read first.", _schema({"path": S["path"], "old_string": S["old_string"], "new_string": S["new_string"], "replace_all": S["replace_all"]}, ["path", "old_string", "new_string"]), editops.edit),
    ("apply_patch", "Apply a multi-hunk, multi-file Codex-style patch in one call (add/update/move/delete).", _schema({"patch": S["patch"]}, ["patch"]), editops.apply_patch),
    ("grep", "Search file contents with ripgrep. Returns path:line:text plus the total match count.", _schema({"pattern": S["pattern"], "path": S["path"], "glob": S["glob"], "max_matches": S["max_matches"], "files_only": S["files_only"]}, ["pattern"]), search.grep),
    ("find", "Find files by name or glob with fd, newest first.", _schema({"pattern": S["pattern"], "path": S["path"], "limit": S["limit"]}, ["pattern"]), search.find),
    ("ls", "List a directory (directories first).", _schema({"path": S["path"]}), fs.ls),
    ("bash", "Run one shell command and return its exit code and output. Long jobs belong in exec_command.", _schema({"command": S["command"], "timeout": S["timeout"]}, ["command"]), shell.bash),
    ("exec_command", "Start a command; returns exit_code if it finishes, else a session_id for write_stdin.", _schema({"command": S["command"], "timeout": S["timeout"]}, ["command"]), shell.exec_command),
    ("write_stdin", "Poll or write to an exec_command session. '' polls; '\\u0003' sends SIGINT.", _schema({"session_id": S["session_id"], "chars": S["chars"], "timeout_ms": S["timeout_ms"], "max_output_bytes": S["max_output_bytes"]}, ["session_id"]), shell.write_stdin),
    ("repo_map", "Orientation for this repository: git state, manifests, file mix, hot files, directories.", _schema({}), view.repo_map),
    ("read_block", "Read the enclosing function/class block around a line or symbol.", _schema({"path": S["path"], "line": S["line"], "symbol": S["symbol"]}, ["path"]), view.read_block),
    ("symbol_outline", "List a file's functions/classes/types with line anchors for read_block.", _schema({"path": S["path"]}, ["path"]), view.symbol_outline),
]


def tool_list() -> list[dict[str, Any]]:
    return [
        {"name": name, "description": description, "inputSchema": schema}
        for name, description, schema, _handler in REGISTRY
    ]


def call_tool(cfg: Config, name: str, arguments: dict[str, Any]) -> tuple[str, bool]:
    for tool_name, _description, schema, handler in REGISTRY:
        if tool_name != name:
            continue
        missing = [key for key in schema.get("required", []) if key not in arguments]
        if missing:
            raise ToolError("missing_argument", f"missing required argument(s): {', '.join(missing)}")
        known = set(schema["properties"])
        extra = set(arguments) - known
        if extra:
            raise ToolError("unknown_argument", f"unknown argument(s): {', '.join(sorted(extra))}")
        try:
            return handler(cfg, **arguments), False
        except ToolError as exc:
            return exc.as_text(), True
    raise ToolError("unknown_tool", f"no such tool: {name}")


def respond(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(cfg: Config, message: dict[str, Any]) -> None:
    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") or {}
    if request_id is None:
        return
    if method == "initialize":
        version = params.get("protocolVersion") or PROTOCOL
        respond({"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "bash-commander", "version": VERSION},
        }})
        return
    if method == "ping":
        respond({"jsonrpc": "2.0", "id": request_id, "result": {}})
        return
    if method == "tools/list":
        respond({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tool_list()}})
        return
    if method == "tools/call":
        name = params.get("name") or ""
        arguments = params.get("arguments") or {}
        try:
            text, is_error = call_tool(cfg, name, arguments)
        except ToolError as exc:
            text, is_error = exc.as_text(), True
        except Exception:  # noqa: BLE001 - must not kill the session
            text, is_error = json.dumps({"error": {"code": "internal", "message": traceback.format_exc(limit=3)}}), True
        respond({"jsonrpc": "2.0", "id": request_id, "result": {
            "content": [{"type": "text", "text": text}],
            "isError": is_error,
        }})
        return
    respond({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"unknown method: {method}"}})


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="pi-style MCP tool server")
    parser.add_argument("--root", help="workspace root (defaults to config or ~/work)")
    parser.add_argument("--config", help="config.json path")
    args = parser.parse_args()
    cfg = load_config(args.config, args.root)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            respond({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        handle(cfg, message)
    shell.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
