"""Config loading and path containment for bash-commander.

The server is deliberately state-free: every tool call resolves paths against
one configured root, so several agents can share one bridge without stepping on
each other's working directory.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    "root": "~/work",
    "read": {"max_lines": 2000, "max_bytes": 49152},
    "grep": {"max_matches": 100, "max_files": 200},
    "find": {"limit": 200},
    "bash": {"timeout_s": 120, "max_output_bytes": 65536},
    "write": {"max_bytes": 2097152},
    "blocked_commands": [
        "sudo", "su", "passwd", "mkfs", "dd", "fdisk", "parted", "mount",
        "umount", "shutdown", "reboot", "poweroff", "iptables", "visudo",
        "useradd", "userdel", "chsh",
    ],
}


class ToolError(Exception):
    """An error that is safe and useful to show the model."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def as_text(self) -> str:
        payload = {"error": {"code": self.code, "message": self.message}}
        if self.hint:
            payload["error"]["hint"] = self.hint
        return json.dumps(payload, ensure_ascii=False)


@dataclass
class Config:
    root: Path
    raw: dict[str, Any] = field(default_factory=dict)

    def section(self, name: str) -> dict[str, Any]:
        return {**DEFAULTS.get(name, {}), **self.raw.get(name, {})}

    @property
    def blocked_commands(self) -> list[str]:
        return list(self.raw.get("blocked_commands", DEFAULTS["blocked_commands"]))


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


def load_config(path: str | os.PathLike[str] | None = None, root_override: str | None = None) -> Config:
    cfg_path = path or os.environ.get("QUICK_PI_CONFIG") or "~/.config/quick-pi-mcp/config.json"
    cfg_path = os.path.expanduser(cfg_path)
    raw: dict[str, Any] = {}
    if os.path.exists(cfg_path):
        try:
            raw = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"cannot read config {cfg_path}: {exc}") from exc
    merged = _merge(DEFAULTS, raw)
    root = root_override or os.environ.get("QUICK_PI_ROOT") or merged["root"]
    root_path = Path(os.path.expanduser(root)).resolve()
    if not root_path.is_dir():
        raise SystemExit(f"root does not exist or is not a directory: {root_path}")
    return Config(root=root_path, raw=merged)


def resolve(cfg: Config, path: str | None, *, must_exist: bool = False) -> Path:
    """Resolve ``path`` inside the configured root, rejecting escapes.

    Symlinks are resolved before the containment check, so a link pointing
    outside the root is rejected too.
    """
    text = (path or ".").strip()
    if not text:
        text = "."
    candidate = Path(os.path.expanduser(text))
    if not candidate.is_absolute():
        candidate = cfg.root / candidate
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise ToolError("invalid_path", f"cannot resolve {text}: {exc}") from exc
    if resolved != cfg.root and cfg.root not in resolved.parents:
        raise ToolError(
            "outside_root",
            f"{text} resolves outside the configured root",
            f"allowed root: {cfg.root}",
        )
    if must_exist and not resolved.exists():
        raise ToolError("not_found", f"no such file or directory: {text}", f"root: {cfg.root}")
    return resolved


def rel(cfg: Config, path: Path) -> str:
    try:
        return str(path.relative_to(cfg.root)) or "."
    except ValueError:
        return str(path)
