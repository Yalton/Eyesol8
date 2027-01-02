"""MCP server exposing the display_* tools over stdio."""

from __future__ import annotations

import functools
import os
import signal
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Image

from eyesol8.adapter import AdapterError
from eyesol8.backends import BACKENDS
from eyesol8.session import Session, SessionRegistry

# One frame at 30 fps: lets the program draw the result of the latest input.
FRAME_SECONDS = 1 / 30

# Clients follow SIGTERM with SIGKILL, the MCP SDK's after 2 seconds, so programs
# get less time to quit than display_stop gives them.
SIGNAL_GRACE_SECONDS = 1.0

registry = SessionRegistry()
_last_input: dict[str, float] = {}


@asynccontextmanager
async def _lifespan(_server: MCPServer) -> AsyncIterator[None]:
    registry.start_reaper()
    try:
        yield
    finally:
        registry.shutdown()


mcp = MCPServer(
    "eyesol8",
    instructions=(
        "Run a program in a private headless display, then screenshot it and "
        "drive it with keyboard and mouse input. Start with display_start, and "
        "always display_stop sessions you no longer need. The default backend is "
        "gamescope unless the server's EYESOL8_DEFAULT_BACKEND variable names another."
    ),
    lifespan=_lifespan,
)


def _tool(**options: Any) -> Callable[[Callable], Callable]:
    """Register a blocking function as a tool that does not outlast its client.

    MCPServer would wait for the function to return even after the client has
    gone, and only then stop the sessions. A thread cannot be interrupted, so
    this leaves it behind; main() ends the process without waiting for it.
    """

    def register(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def run(**kwargs: Any) -> Any:
            call = functools.partial(fn, **kwargs)
            return await anyio.to_thread.run_sync(call, abandon_on_cancel=True)

        mcp.tool(**options)(run)
        return fn

    return register


def _session(session_id: str) -> Session:
    try:
        session = registry.get(session_id)
    except KeyError:
        raise ToolError(f"no session {session_id!r}; display_list shows live sessions") from None
    session.touch()
    return session


def _wait(session: Session, log_regex: str | None, seconds: float | None, timeout: float) -> str:
    if seconds:
        time.sleep(seconds)
    if log_regex is None:
        return f"waited {seconds or 0}s"
    try:
        return session.wait_for_log(log_regex, timeout=timeout)
    except TimeoutError as e:
        raise ToolError(str(e)) from None


def _default_backend() -> str:
    """The backend ``display_start`` uses when called without one.

    Reads ``EYESOL8_DEFAULT_BACKEND``; unset or empty values default to
    ``gamescope``, and an unknown name raises ValueError listing the valid ones.
    """
    name = os.environ.get("EYESOL8_DEFAULT_BACKEND", "").strip()
    if not name:
        return "gamescope"
    if name not in BACKENDS:
        raise ValueError(
            f"unknown default backend {name!r}; set EYESOL8_DEFAULT_BACKEND to one of "
            f"{', '.join(BACKENDS)}"
        )
    return name


@_tool()
def display_start(
    command: list[str],
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    width: int = 1280,
    height: int = 720,
    ready_regex: str | None = None,
    ready_seconds: float | None = None,
    ready_frame: bool = False,
    backend: str | None = None,
) -> dict[str, Any]:
    """Start a program in its own headless display.

    ``backend`` is "gamescope" (needs a GPU), "xvfb" (software rendering, no
    GPU; Godot needs --rendering-driver opengl3 there) or "wlroots" (headless
    cage for Wayland-only apps such as GTK4). Leave it out to use the server's
    ``EYESOL8_DEFAULT_BACKEND``, or gamescope when that is not set.

    Optionally waits before returning: ``ready_frame`` until the program has
    drawn its first frame, then ``ready_seconds``, then until a log line
    matches ``ready_regex`` (30s timeout each). A first frame may still be a
    splash screen; games often need a second or two more before input works.
    ``ready_frame`` does not wait on the wlroots backend.

    A program that cannot be executed is an error with its last log lines. One
    that starts and then exits is not; display_logs and display_stop report it.
    """
    try:
        if backend is None:
            backend = _default_backend()
        session = registry.start(
            command, cwd=cwd, env=env, width=width, height=height, backend=backend
        )
    except (RuntimeError, ValueError, OSError) as e:
        raise ToolError(str(e)) from None
    try:
        if ready_frame:
            try:
                session.wait_for_frame(timeout=30)
            except RuntimeError as e:
                raise ToolError(str(e)) from None
        if ready_regex is not None or ready_seconds:
            _wait(session, ready_regex, ready_seconds, timeout=30)
    except ToolError as e:
        registry.stop(session.id, grace_seconds=0)
        raise ToolError(f"program never became ready: {e}") from None
    return {"session_id": session.id, "display": session.display, "pid": session.pid}


@_tool(structured_output=False)
def display_screenshot(
    session_id: str,
    region: list[int] | None = None,
    scale: float | None = None,
    save_to: str | None = None,
    source: str = "compositor",
) -> list[Any]:
    """Capture the session's display as a PNG.

    ``region`` is [x, y, w, h] in display pixels; ``scale`` in (0, 1] shrinks
    the image; ``save_to`` also writes the PNG to that path. ``source="engine"``
    takes the game's own viewport via the engine adapter (Godot add-on) instead
    of the composited display.
    """
    session = _session(session_id)
    if region is not None and len(region) != 4:
        raise ToolError(f"region must be [x, y, w, h], got {region}")
    wait = _last_input.get(session_id, 0) + FRAME_SECONDS - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    try:
        png = session.screenshot(
            region=tuple(region) if region else None, scale=scale, save_to=save_to, source=source
        )
    except (RuntimeError, ValueError, OSError) as e:
        raise ToolError(str(e)) from None
    content: list[Any] = [Image(data=png, format="png")]
    if save_to is not None:
        content.append(f"saved to {save_to}")
    return content


@_tool()
def display_input(session_id: str, actions: list[dict[str, Any]]) -> int:
    """Send keyboard and mouse input; returns how many actions were applied.

    Actions, applied in order: {"key": "ctrl+s"}, {"text": "hello"},
    {"move": [x, y]}, {"click": [x, y], "button": 1},
    {"drag": [[x1, y1], [x2, y2]], "button": 1}, {"scroll": dy} (positive is
    down), {"wait": ms}. A bad action list sends nothing.
    """
    session = _session(session_id)
    try:
        count = session.input(actions)
    except (ValueError, TypeError, RuntimeError) as e:
        raise ToolError(str(e)) from None
    _last_input[session_id] = time.monotonic()
    return count


@_tool()
def display_logs(
    session_id: str, tail: int = 200, grep: str | None = None, since: int | None = None
) -> dict[str, Any]:
    """Return the program's recent stdout/stderr lines.

    Pass the returned ``cursor`` back as ``since`` to get only newer lines.
    """
    session = _session(session_id)
    lines, cursor = session.logs(tail=tail, grep=grep, since=since)
    return {"lines": lines, "cursor": cursor}


@_tool()
def display_wait(
    session_id: str,
    log_regex: str | None = None,
    seconds: float | None = None,
    timeout: float = 30,
) -> str:
    """Wait ``seconds``, then (if given) until a log line matches ``log_regex``.

    Returns the matched line, or an error after ``timeout`` seconds.
    """
    return _wait(_session(session_id), log_regex, seconds, timeout)


@_tool()
def display_query(
    session_id: str, cmd: str, args: dict[str, Any] | None = None, timeout: float = 10
) -> dict[str, Any]:
    """Send a command to the engine adapter inside the program (Godot add-on).

    Commands: "tree" {root?, max_depth?, details?} lists nodes;
    "action" {name, frames?} presses an InputMap action; "frame_wait" {n?};
    "time_scale" {value?} returns the previous scale. For frames use
    display_screenshot with source="engine". Returns {"result": ...}.
    """
    session = _session(session_id)
    try:
        return {"result": session.query(cmd, args, timeout=timeout)}
    except AdapterError as e:
        raise ToolError(str(e)) from None


@_tool()
def display_list() -> list[dict[str, Any]]:
    """List live sessions with their command, size and uptime."""
    now = time.monotonic()
    return [
        {
            "session_id": s.id,
            "command": s.command,
            "width": s.width,
            "height": s.height,
            "uptime_seconds": round(now - s.started_at, 1),
            "backend": s.backend.name,
            "running": s.running,
        }
        for s in registry.list()
    ]


@_tool()
def display_stop(session_id: str, grace_seconds: float = 3) -> dict[str, Any]:
    """Stop the program and its display; returns its exit code and last log lines."""
    try:
        result = registry.stop(session_id, grace_seconds=grace_seconds)
    except KeyError:
        raise ToolError(f"no session {session_id!r}") from None
    _last_input.pop(session_id, None)
    return {"exit_code": result.exit_code, "last_lines": result.last_lines}


def _exit_on_signal(wakeup: int, signums: set[int]) -> None:
    """Wait for one of ``signums`` to arrive on ``wakeup``, then shut down and exit."""
    while (signum := os.read(wakeup, 1)[0]) not in signums:
        pass
    try:
        registry.shutdown(grace_seconds=SIGNAL_GRACE_SECONDS)
    finally:
        # Not sys.exit: that waits for running tool calls and for stdin to close.
        os._exit(128 + signum)


def _handle_signals() -> None:
    """Stop every session on SIGTERM and SIGHUP; programs outlive the server otherwise.

    Python runs signal handlers only in the main thread, and a signal that lands
    just before that thread starts waiting for input does not wake it: the
    handler would run only at the client's next message. Python also writes each
    signal to the wakeup descriptor at once, so a thread reads it from there.
    """
    # nohup ignores SIGHUP
    signums = {s for s in (signal.SIGTERM, signal.SIGHUP) if signal.getsignal(s) != signal.SIG_IGN}
    receiving, sending = os.pipe()
    os.set_blocking(sending, False)  # set_wakeup_fd requires it
    signal.set_wakeup_fd(sending, warn_on_full_buffer=False)
    threading.Thread(target=_exit_on_signal, args=(receiving, signums), daemon=True).start()
    for signum in signums:
        # Only signals with a Python handler reach the wakeup descriptor.
        signal.signal(signum, lambda _signum, _frame: None)


def main() -> None:
    try:
        _default_backend()  # a bad setting should stop the server, not each call
    except ValueError as e:
        sys.exit(f"eyesol8: {e}")
    _handle_signals()
    try:
        mcp.run("stdio")
    finally:
        registry.shutdown()
    # Not a plain return: Python would first wait for tool calls left behind.
    os._exit(0)
