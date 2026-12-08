"""read / write / ls."""
from __future__ import annotations

import os
import stat as statmod
from pathlib import Path

from config import Config, ToolError, rel, resolve


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def read(cfg: Config, path: str, offset: int = 0, limit: int | None = None) -> str:
    limits = cfg.section("read")
    max_lines = int(limits["max_lines"])
    max_bytes = int(limits["max_bytes"])
    target = resolve(cfg, path, must_exist=True)
    if not target.is_file():
        raise ToolError("not_a_file", f"{path} is not a regular file")
    data = target.read_bytes()
    if _is_binary(data):
        raise ToolError("binary_file", f"{path} looks binary", "use bash (e.g. xxd, file) instead")
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    total = len(lines)
    start = max(0, int(offset))
    if start >= total and total > 0:
        raise ToolError("offset_past_eof", f"offset {start} is past end of file ({total} lines)")
    end = total if limit is None else min(total, start + max(0, int(limit)))
    selected = lines[start:end]
    truncated = False
    out: list[str] = []
    used = 0
    for index, line in enumerate(selected, start=start + 1):
        rendered = f"{index}→{line}"
        used += len(rendered.encode("utf-8")) + 1
        if len(out) >= max_lines or used > max_bytes:
            truncated = True
            break
        out.append(rendered)
    head = f"# {rel(cfg, target)} (lines {start + 1}-{start + len(out)} of {total})"
    tail: list[str] = []
    if truncated or end < total:
        remaining = total - (start + len(out))
        tail.append(f"# truncated: {remaining} more line(s); continue with offset={start + len(out)}")
    return "\n".join([head, *out, *tail])


def write(cfg: Config, path: str, content: str) -> str:
    limit = int(cfg.section("write")["max_bytes"])
    payload = content.encode("utf-8")
    if len(payload) > limit:
        raise ToolError("too_large", f"content is {len(payload)} bytes, limit is {limit}")
    target = resolve(cfg, path)
    if target.exists() and target.is_dir():
        raise ToolError("is_directory", f"{path} is a directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    lines = payload.count(b"\n") + (0 if payload.endswith(b"\n") or not payload else 1)
    return f"wrote {rel(cfg, target)}: {lines} line(s), {len(payload)} byte(s)"


def ls(cfg: Config, path: str = ".") -> str:
    target = resolve(cfg, path, must_exist=True)
    if not target.is_dir():
        raise ToolError("not_a_directory", f"{path} is not a directory")
    entries = []
    for entry in os.scandir(target):
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        kind = "d" if entry.is_dir(follow_symlinks=False) else ("l" if entry.is_symlink() else "f")
        mode = statmod.filemode(st.st_mode) if kind == "d" else ""
        entries.append((kind != "d", entry.name.lower(), kind, mode, st.st_size, entry.name))
    entries.sort()
    lines = [f"# {rel(cfg, target)} ({len(entries)} entries)"]
    for _, _, kind, mode, size, name in entries[:500]:
        suffix = "/" if kind == "d" else ""
        lines.append(f"{kind} {size:>9} {name}{suffix}" if kind != "d" else f"{kind} {'-':>9} {name}/ {mode}")
    if len(entries) > 500:
        lines.append(f"# truncated: {len(entries) - 500} more entries")
    return "\n".join(lines)


TOOLS = {
    "read": read,
    "write": write,
    "ls": ls,
}
