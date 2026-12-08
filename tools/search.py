"""grep (ripgrep) and find (fd): direct exec, never through a shell."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from config import Config, ToolError, rel, resolve


def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise ToolError("unavailable", f"{binary} is not installed", f"install {binary} or adjust PATH")
    return path


def grep(
    cfg: Config,
    pattern: str,
    path: str = ".",
    glob: str | None = None,
    max_matches: int | None = None,
    files_only: bool = False,
) -> str:
    limits = cfg.section("grep")
    cap = int(max_matches or limits["max_matches"])
    target = resolve(cfg, path, must_exist=True)
    rg = _require("rg")
    args = [rg, "--color", "never", "--no-heading", "--with-filename", "--line-number"]
    if glob:
        args += ["--glob", glob]
    if files_only:
        args += ["--files-with-matches", "-e", pattern, str(target)]
    else:
        args += ["--json", "-e", pattern, str(target)]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if proc.returncode not in (0, 1):
        raise ToolError("grep_failed", (proc.stderr or "").strip()[:400] or f"rg exited {proc.returncode}")
    total = 0
    rows: list[str] = []
    if files_only:
        files = [line for line in proc.stdout.splitlines() if line]
        total = len(files)
        rows = [str(Path(f).relative_to(cfg.root)) if str(f).startswith(str(cfg.root)) else f for f in files[:cap]]
    else:
        for line in proc.stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") != "match":
                continue
            total += 1
            if len(rows) >= cap:
                continue
            data = event["data"]
            file_path = data["path"]["text"]
            try:
                shown = str(Path(file_path).relative_to(cfg.root))
            except ValueError:
                shown = file_path
            text = data["lines"]["text"].rstrip("\n")
            rows.append(f"{shown}:{data['line_number']}:{text}")
    head = f"# grep {pattern!r} in {rel(cfg, target)}: {total} match(es)"
    if total > len(rows):
        head += f", showing {len(rows)}"
    return "\n".join([head, *rows])


def find(cfg: Config, pattern: str, path: str = ".", limit: int | None = None) -> str:
    limits = cfg.section("find")
    cap = int(limit or limits["limit"])
    target = resolve(cfg, path, must_exist=True)
    fd = _require("fd")
    args = [fd, "--type", "f", "--color", "never", "--glob", "-0", pattern, str(target)]
    proc = subprocess.run(args, capture_output=True, timeout=120)
    if proc.returncode not in (0, 1):
        raise ToolError("find_failed", proc.stderr.decode("utf-8", "replace").strip()[:400])
    files = [p for p in proc.stdout.decode("utf-8", "replace").split("\0") if p]
    entries = []
    for item in files:
        try:
            st = os.stat(item)
        except OSError:
            continue
        entries.append((st.st_mtime, st.st_size, item))
    entries.sort(reverse=True)
    rows = [f"{entry[1]:>9} {_rel(cfg, entry[2])}" for entry in entries[:cap]]
    head = f"# find {pattern!r} in {rel(cfg, target)}: {len(entries)} file(s)"
    if len(entries) > len(rows):
        head += f", showing {len(rows)} (newest first)"
    return "\n".join([head, *rows])


def _rel(cfg: Config, item: str) -> str:
    try:
        return str(Path(item).relative_to(cfg.root))
    except ValueError:
        return item
