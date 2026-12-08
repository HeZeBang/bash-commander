"""bash (one-shot) and exec_command/write_stdin (persistent sessions)."""
from __future__ import annotations

import os
import selectors
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field

from config import Config, ToolError

_sessions: dict[str, "Session"] = {}

# Clients disagree on how to spell Ctrl-C: some send the real U+0003 control
# character, others the six-character escape sequence "\u0003" (or "^C").
INTERRUPTS = {"\u0003", "\\u0003", "^C", "\\x03", "\x03"}


@dataclass
class Session:
    proc: subprocess.Popen
    id: str
    output: bytearray = field(default_factory=bytearray)
    cursor: int = 0

    @property
    def alive(self) -> bool:
        return self.proc.poll() is None


def _blocked(cfg: Config, command: str) -> None:
    head = command.strip().split()
    if not head:
        raise ToolError("empty_command", "command must not be empty")
    name = os.path.basename(head[0])
    for banned in cfg.blocked_commands:
        if name == banned or command.strip().startswith(banned + " "):
            raise ToolError(
                "blocked",
                f"command '{banned}' is blocked by policy",
                "ask the user to run it interactively if it is really needed",
            )


def _truncate(data: bytes, limit: int) -> str:
    if len(data) <= limit:
        return data.decode("utf-8", "replace")
    head = data[:limit].decode("utf-8", "replace")
    return head + f"\n# truncated: {len(data) - limit} more byte(s)"


def bash(cfg: Config, command: str, timeout: float | None = None) -> str:
    settings = cfg.section("bash")
    limit = int(settings["max_output_bytes"])
    wait_s = float(timeout or settings["timeout_s"])
    _blocked(cfg, command)
    started = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cfg.root),
            capture_output=True,
            timeout=wait_s,
            start_new_session=True,
        )
    except subprocess.TimeoutExpired as exc:
        out = _truncate(exc.stdout or b"", limit)
        err = _truncate(exc.stderr or b"", limit)
        return f"# exit=124 (timeout after {wait_s:.0f}s)\n{out}\n{err}".strip()
    elapsed = time.monotonic() - started
    body = []
    if proc.stdout:
        body.append(_truncate(proc.stdout, limit))
    if proc.stderr:
        body.append("# stderr\n" + _truncate(proc.stderr, limit))
    header = f"# exit={proc.returncode} ({elapsed:.2f}s)"
    return "\n".join([header, *body]).strip()


def _drain(session: Session, timeout_ms: int) -> str:
    deadline = time.monotonic() + max(0, timeout_ms) / 1000.0
    selector = selectors.DefaultSelector()
    selector.register(session.proc.stdout, selectors.EVENT_READ)
    while True:
        if session.proc.stdout is not None:
            ready = selector.select(max(0.0, min(0.05, deadline - time.monotonic())))
        else:
            ready = []
        for _key, _ in ready:
            chunk = os.read(session.proc.stdout.fileno(), 65536)
            if not chunk:
                break
            session.output.extend(chunk)
        if session.proc.poll() is not None:
            rest = session.proc.stdout.read() if session.proc.stdout else b""
            if rest:
                session.output.extend(rest)
            break
        if time.monotonic() >= deadline:
            break
    selector.close()
    new = bytes(session.output[session.cursor:])
    session.cursor = len(session.output)
    return new.decode("utf-8", "replace")


def exec_command(cfg: Config, command: str, timeout: float | None = None) -> str:
    _blocked(cfg, command)
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=str(cfg.root),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    session = Session(proc=proc, id=f"s-{uuid.uuid4().hex[:12]}")
    _sessions[session.id] = session
    try:
        proc.wait(timeout=float(timeout or 0.8))
    except subprocess.TimeoutExpired:
        pass
    output = _drain(session, 300)
    if proc.poll() is not None:
        _sessions.pop(session.id, None)
        _close(session)
        return f"# exit={proc.returncode}\n{output}".strip()
    return f"# session={session.id}\n{output}".strip()


def write_stdin(
    cfg: Config,
    session_id: str,
    chars: str = "",
    timeout_ms: int = 10000,
    max_output_bytes: int | None = None,
) -> str:
    session = _sessions.get(session_id)
    if not session:
        raise ToolError("no_session", f"unknown session: {session_id}", "call exec_command first")
    limit = int(max_output_bytes or cfg.section("bash")["max_output_bytes"])
    if chars in INTERRUPTS:
        try:
            os.killpg(os.getpgid(session.proc.pid), signal.SIGINT)
        except ProcessLookupError:
            pass
    elif chars:
        if session.proc.stdin:
            try:
                session.proc.stdin.write(chars.encode("utf-8"))
                session.proc.stdin.flush()
            except (BrokenPipeError, ValueError):
                pass
    output = _drain(session, int(timeout_ms))
    if len(output.encode("utf-8")) > limit:
        output = output.encode("utf-8")[:limit].decode("utf-8", "replace") + "\n# truncated"
    if session.proc.poll() is not None:
        code = session.proc.returncode
        _sessions.pop(session_id, None)
        _close(session)
        return f"# exit={code}\n{output}".strip()
    return f"# session={session_id} running\n{output}".strip()


def _close(session: Session) -> None:
    for stream in (session.proc.stdin, session.proc.stdout):
        try:
            if stream:
                stream.close()
        except OSError:
            pass


def shutdown() -> None:
    for session in list(_sessions.values()):
        try:
            os.killpg(os.getpgid(session.proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    _sessions.clear()
