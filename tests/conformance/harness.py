"""Start a real lauren-mcp fixture server on stdio or Streamable HTTP.

A target is either a *command* (stdio: the caller owns the pipes) or a *URL*
(Streamable HTTP on an ephemeral loopback port).  The HTTP target is a real
subprocess bound to a real socket -- deliberately not the in-process ASGI
test client, so an external process (the official Node suite) can reach it.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = "tests.conformance._serve"
#: Generous: a cold interpreter on a loaded CI box can take well over 10 s to import.
STARTUP_TIMEOUT = 90.0


@dataclass(frozen=True)
class Target:
    """How to reach a server under test."""

    transport: str  # "stdio" | "streamable"
    command: list[str] | None = None
    url: str | None = None

    def suite_args(self) -> list[str]:
        """Arguments for the official suite (it takes ``--url`` for server mode)."""
        if self.url is not None:
            return ["--url", self.url]
        assert self.command is not None
        return ["--command", " ".join(self.command)]


def _env() -> dict[str, str]:
    src = str(ROOT / "src")
    existing = os.environ.get("PYTHONPATH")
    return {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([src, str(ROOT), *([existing] if existing else [])]),
    }


def stdio_command() -> list[str]:
    return [sys.executable, "-m", MODULE, "--transport", "stdio"]


def spawn_stdio() -> subprocess.Popen[bytes]:
    """Start the stdio fixture with piped stdin/stdout; caller must :func:`stop` it."""
    return subprocess.Popen(  # noqa: S603
        stdio_command(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=ROOT,
        env=_env(),
        start_new_session=True,
    )


@contextlib.contextmanager
def stdio_target() -> Iterator[Target]:
    yield Target("stdio", command=stdio_command())


@contextlib.contextmanager
def http_target(
    timeout: float = STARTUP_TIMEOUT,
    *,
    stateless: bool = False,
    env: dict[str, str] | None = None,
) -> Iterator[Target]:
    """Bind a real TCP port, yield its URL, and always reap the child.

    *stateless* serves legacy-era clients without sessions (``stateless_http=True``);
    *env* adds environment variables to the child, e.g. a shared MRTR secret.
    """
    port = free_port()
    proc = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-m",
            MODULE,
            "--transport",
            "streamable",
            "--port",
            str(port),
            *(["--stateless"] if stateless else []),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=ROOT,
        env={**_env(), **(env or {})},
        start_new_session=True,
    )
    try:
        wait_port(port, timeout=timeout, proc=proc)
        yield Target("streamable", url=f"http://127.0.0.1:{port}/mcp")
    finally:
        stop(proc)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_port(port: int, *, timeout: float, proc: subprocess.Popen[bytes] | None = None) -> None:
    """Poll until *port* accepts a connection; ``TimeoutError`` after *timeout*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"fixture server exited early with code {proc.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise TimeoutError(f"port {port} did not accept connections within {timeout}s")


def stop(proc: subprocess.Popen[bytes]) -> None:
    """Terminate *proc*'s whole process group and wait; never leaves an orphan."""
    if proc.poll() is None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    for pipe in (proc.stdin, proc.stdout):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
