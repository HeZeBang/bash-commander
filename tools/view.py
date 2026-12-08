"""repo_map / read_block / symbol_outline: cheap structure views."""
from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from config import Config, ToolError, rel, resolve

SYMBOL_RE = re.compile(
    r"^(?P<indent>\s*)(?:(?:async|public|private|protected|static|export|pub)\s+)*"
    r"(?P<kind>def|class|function|func|fn|type|interface|struct|impl|trait|enum|module)\s+"
    r"(?P<name>[A-Za-z_][\w]*)"
)
MANIFESTS = [
    "package.json", "pyproject.toml", "setup.py", "Cargo.toml", "go.mod",
    "pom.xml", "build.gradle", "Makefile", "Dockerfile", "compose.yaml",
    "docker-compose.yml", "requirements.txt", "tsconfig.json",
]


def _git(cfg: Config, *args: str) -> str:
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cfg.root), capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def repo_map(cfg: Config) -> str:
    lines = [f"# {cfg.root}"]
    branch = _git(cfg, "rev-parse", "--abbrev-ref", "HEAD")
    status = _git(cfg, "status", "--porcelain")
    if branch:
        changed = len(status.splitlines()) if status else 0
        lines.append(f"git: {branch}, {changed} changed path(s)")
    found = [name for name in MANIFESTS if (cfg.root / name).exists()]
    if found:
        lines.append("manifests: " + ", ".join(found))
    counts: Counter[str] = Counter()
    files = 0
    for base, dirs, names in os.walk(cfg.root):
        dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}]
        for name in names:
            files += 1
            suffix = Path(name).suffix.lower() or "(none)"
            counts[suffix] += 1
            if files >= 20000:
                break
        if files >= 20000:
            break
    if files:
        top = ", ".join(f"{ext} {count}" for ext, count in counts.most_common(8))
        lines.append(f"files: {files} ({top})")
    recent = _git(cfg, "log", "--pretty=format:", "--name-only", "-n", "20")
    if recent:
        hot = Counter(line for line in recent.splitlines() if line)
        lines.append("recent: " + ", ".join(f"{name} ({count})" for name, count in hot.most_common(8)))
    entries = sorted(p.name + "/" for p in cfg.root.iterdir() if p.is_dir() and not p.name.startswith("."))
    if entries:
        lines.append("dirs: " + ", ".join(entries[:12]))
    return "\n".join(lines)


def _numbered(lines: list[str], start: int, end: int) -> list[str]:
    return [f"{i + 1}→{lines[i]}" for i in range(start, end)]


def read_block(cfg: Config, path: str, line: int | None = None, symbol: str | None = None) -> str:
    target = resolve(cfg, path, must_exist=True)
    if not target.is_file():
        raise ToolError("not_a_file", f"{path} is not a regular file")
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return f"# {rel(cfg, target)} is empty"
    if symbol:
        # Prefer a definition line: the same name also appears in call sites
        # (e.g. `root_path.resolve()` inside load_config), and anchoring there
        # would return the wrong block.
        wanted = re.compile(rf"\b{re.escape(symbol)}\b")
        index = None
        for i, text in enumerate(lines):
            match = SYMBOL_RE.match(text)
            if match and match.group("name") == symbol:
                index = i
                break
        if index is None:
            index = next((i for i, text in enumerate(lines) if wanted.search(text)), None)
        if index is None:
            raise ToolError("not_found", f"symbol {symbol!r} not found in {rel(cfg, target)}")
    else:
        index = max(0, min(len(lines) - 1, int(line or 1) - 1))

    def indent_of(text: str) -> int:
        return len(text) - len(text.lstrip())

    started_here = True
    start = index
    for i in range(index - 1, -1, -1):
        text = lines[i]
        if not text.strip():
            continue
        if text.lstrip().startswith("@"):
            start = i
            started_here = False
            continue
        current = indent_of(text)
        if current < indent_of(lines[index]):
            start = i
            started_here = False
        break

    end = index
    base = indent_of(lines[start])
    for i in range(index + 1, len(lines)):
        text = lines[i]
        if not text.strip():
            end = i
            continue
        if indent_of(text) <= base:
            break
        end = i
    while end > start and not lines[end].strip():
        end -= 1
    body = _numbered(lines, start, end + 1)
    head = f"# {rel(cfg, target)} block lines {start + 1}-{end + 1} of {len(lines)}"
    return "\n".join([head, *body])


def symbol_outline(cfg: Config, path: str) -> str:
    target = resolve(cfg, path, must_exist=True)
    if not target.is_file():
        raise ToolError("not_a_file", f"{path} is not a regular file")
    rows: list[str] = []
    for number, text in enumerate(target.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        match = SYMBOL_RE.match(text)
        if not match:
            continue
        depth = len(match.group("indent")) // 2
        rows.append(f"{number:>5}  {'  ' * depth}{match.group('kind')} {match.group('name')}")
        if len(rows) >= 200:
            rows.append("# truncated at 200 symbols")
            break
    head = f"# {rel(cfg, target)}: {len(rows)} symbol(s)"
    return "\n".join([head, *rows])
