"""edit (unique string replace) and apply_patch (Codex-style patch envelope)."""
from __future__ import annotations

import re
from pathlib import Path

from config import Config, ToolError, rel, resolve

CONTEXT_LINES = 3


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _context(text: str, line_no: int) -> str:
    lines = text.splitlines()
    start = max(0, line_no - 1 - CONTEXT_LINES)
    end = min(len(lines), line_no - 1 + CONTEXT_LINES + 1)
    return "\n".join(f"{i + 1:>5} | {lines[i]}" for i in range(start, end))


def edit(
    cfg: Config,
    path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
) -> str:
    if old_string == "":
        raise ToolError("empty_old_string", "old_string must not be empty", "use write for whole-file changes")
    target = resolve(cfg, path, must_exist=True)
    if not target.is_file():
        raise ToolError("not_a_file", f"{path} is not a regular file")
    text = target.read_text(encoding="utf-8", errors="replace")
    positions: list[int] = []
    cursor = 0
    while True:
        found = text.find(old_string, cursor)
        if found < 0:
            break
        positions.append(found)
        cursor = found + len(old_string)
    if not positions:
        raise ToolError(
            "not_found",
            f"old_string not found in {rel(cfg, target)}",
            "read the file first; match whitespace and indentation exactly",
        )
    if len(positions) > 1 and not replace_all:
        candidates = [f"line {_line_of(text, pos)}" for pos in positions[:5]]
        first = _line_of(text, positions[0])
        raise ToolError(
            "ambiguous",
            f"old_string matches {len(positions)} places in {rel(cfg, target)}",
            "candidates: " + ", ".join(candidates) + "\n" + _context(text, first) + "\n"
            "add surrounding context, or pass replace_all=true",
        )
    if replace_all:
        updated = text.replace(old_string, new_string)
        changed = len(positions)
    else:
        updated = text[: positions[0]] + new_string + text[positions[0] + len(old_string):]
        changed = 1
    target.write_text(updated, encoding="utf-8")
    first_line = _line_of(text, positions[0])
    return f"edited {rel(cfg, target)}: {changed} replacement(s), first change at line {first_line}"


class _PatchError(ToolError):
    pass


def apply_patch(cfg: Config, patch: str) -> str:
    lines = patch.replace("\r\n", "\n").splitlines()
    if not lines or lines[0].strip() != "*** Begin Patch":
        raise ToolError("bad_patch", "patch must start with '*** Begin Patch'")
    if lines[-1].strip() != "*** End Patch":
        raise ToolError("bad_patch", "patch must end with '*** End Patch'")
    index = 1
    summary: list[str] = []
    while index < len(lines) - 1:
        header = lines[index].strip()
        index += 1
        if not header:
            continue
        if header.startswith("*** Add File:"):
            path = header.split(":", 1)[1].strip()
            body: list[str] = []
            while index < len(lines) - 1 and not lines[index].startswith("*** "):
                raw = lines[index]
                index += 1
                body.append(raw[1:] if raw.startswith("+") else raw)
            target = resolve(cfg, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(body) + ("\n" if body else ""), encoding="utf-8")
            summary.append(f"added {rel(cfg, target)} ({len(body)} lines)")
        elif header.startswith("*** Delete File:"):
            path = header.split(":", 1)[1].strip()
            target = resolve(cfg, path, must_exist=True)
            if target.is_dir():
                raise ToolError("is_directory", f"refusing to delete directory: {path}")
            target.unlink()
            summary.append(f"deleted {rel(cfg, target)}")
        elif header.startswith("*** Update File:"):
            path = header.split(":", 1)[1].strip()
            target = resolve(cfg, path, must_exist=True)
            move_to: str | None = None
            if index < len(lines) - 1 and lines[index].startswith("*** Move to:"):
                move_to = lines[index].split(":", 1)[1].strip()
                index += 1
            hunks: list[tuple[list[str], list[str]]] = []
            old_block: list[str] = []
            new_block: list[str] = []
            while index < len(lines) - 1 and not lines[index].startswith("*** "):
                raw = lines[index]
                index += 1
                if raw.startswith("@@"):
                    if old_block or new_block:
                        hunks.append((old_block, new_block))
                        old_block, new_block = [], []
                    continue
                tag, rest = raw[:1], raw[1:]
                if tag in (" ", ""):
                    old_block.append(rest)
                    new_block.append(rest)
                elif tag == "-":
                    old_block.append(rest)
                elif tag == "+":
                    new_block.append(rest)
            if old_block or new_block:
                hunks.append((old_block, new_block))
            if not hunks:
                raise ToolError("bad_patch", f"no hunks for {path}")
            text = target.read_text(encoding="utf-8", errors="replace")
            cursor = 0
            for number, (old_lines, new_lines) in enumerate(hunks, start=1):
                needle = "\n".join(old_lines)
                if needle == "":
                    raise ToolError("bad_patch", f"hunk {number} for {path} has no context")
                found = text.find(needle, cursor)
                if found < 0:
                    found = text.find(needle)
                if found < 0:
                    raise _PatchError(
                        "patch_failed",
                        f"hunk {number} of {path} does not match the file",
                        "read the file and regenerate the hunk with exact context",
                    )
                text = text[:found] + "\n".join(new_lines) + text[found + len(needle):]
                cursor = found + len("\n".join(new_lines))
            target.write_text(text, encoding="utf-8")
            summary.append(f"updated {rel(cfg, target)} ({len(hunks)} hunk(s))")
            if move_to:
                destination = resolve(cfg, move_to)
                destination.parent.mkdir(parents=True, exist_ok=True)
                target.replace(destination)
                summary.append(f"moved {rel(cfg, target)} -> {rel(cfg, destination)}")
        else:
            raise ToolError("bad_patch", f"unknown patch header: {header[:120]}")
    if not summary:
        raise ToolError("bad_patch", "patch contained no operations")
    return "\n".join(summary)
