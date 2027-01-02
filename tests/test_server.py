import base64
import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import anyio
import pytest
from conftest import (
    FIXTURE,
    needs_gamescope,
    needs_godot,
    needs_xvfb,
    session_processes,
    software_backends,
)
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from PIL import Image

from eyesol8.server import _default_backend

REPO = Path(__file__).parent.parent
TOOLS = {
    "display_start",
    "display_screenshot",
    "display_input",
    "display_logs",
    "display_wait",
    "display_list",
    "display_stop",
    "display_query",
}


def server_params(**env) -> StdioServerParameters:
    return StdioServerParameters(
        command="uv",
        args=["run", "--directory", str(REPO), "eyesol8"],
        env={k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV",)} | env,
    )


def pixel(result, xy):
    images = [c for c in result.content if c.type == "image"]
    assert len(images) == 1, result
    assert images[0].mime_type == "image/png"
    img = Image.open(io.BytesIO(base64.b64decode(images[0].data))).convert("RGB")
    return img.getpixel(xy)


async def call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    assert not result.is_error, result.content
    return result


@needs_gamescope
@needs_godot
def test_server_drives_godot_scene(no_leaks):
    async def run():
        async with Client(server_params(), read_timeout_seconds=60) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            assert TOOLS <= tools

            started = await call(
                client,
                "display_start",
                {
                    "command": ["godot", "--audio-driver", "Dummy", "--path", str(FIXTURE)],
                    "width": 640,
                    "height": 360,
                    "ready_regex": "Godot Engine",
                    "ready_frame": True,
                },
            )
            info = started.structured_content
            sid = info["session_id"]
            assert info["display"].startswith(":") and info["pid"] > 0
            try:
                listed = (await call(client, "display_list")).structured_content
                assert [s["session_id"] for s in listed["result"]] == [sid]

                # Godot shows its grey boot splash before the scene.
                with anyio.fail_after(40):
                    while pixel(
                        await call(client, "display_screenshot", {"session_id": sid}), (5, 5)
                    ) != (255, 0, 0):
                        await anyio.sleep(0.25)

                applied = await call(
                    client, "display_input", {"session_id": sid, "actions": [{"click": [100, 100]}]}
                )
                assert applied.structured_content["result"] == 1
                shot = await call(client, "display_screenshot", {"session_id": sid})
                assert pixel(shot, (5, 5)) == (0, 255, 0)

                engine = await call(
                    client, "display_screenshot", {"session_id": sid, "source": "engine"}
                )
                assert pixel(engine, (5, 5)) == (0, 255, 0)
                tree = await call(
                    client,
                    "display_query",
                    {"session_id": sid, "cmd": "tree", "args": {"max_depth": 1}},
                )
                paths = [n["path"] for n in tree.structured_content["result"]]
                assert "/root/Main" in paths
                bad = await client.call_tool("display_query", {"session_id": sid, "cmd": "explode"})
                assert bad.is_error and "unknown cmd" in bad.content[0].text

                waited = await call(
                    client, "display_wait", {"session_id": sid, "log_regex": r"CLICK \(100"}
                )
                assert "CLICK" in waited.content[0].text
                logs = (
                    await call(client, "display_logs", {"session_id": sid, "grep": "CLICK"})
                ).structured_content
                assert logs["lines"] and logs["cursor"] > 0
            finally:
                stopped = await call(client, "display_stop", {"session_id": sid})
            assert "last_lines" in stopped.structured_content

            missing = await client.call_tool("display_logs", {"session_id": sid})
            assert missing.is_error

    anyio.run(run)


@needs_gamescope
def test_server_stops_sessions_on_exit(no_leaks):
    async def run():
        async with Client(server_params(), read_timeout_seconds=60) as client:
            await call(client, "display_start", {"command": ["sleep", "60"]})

    anyio.run(run)


def test_default_backend_valid(monkeypatch):
    monkeypatch.setenv("EYESOL8_DEFAULT_BACKEND", "xvfb")
    assert _default_backend() == "xvfb"


def test_default_backend_unset(monkeypatch):
    monkeypatch.delenv("EYESOL8_DEFAULT_BACKEND", raising=False)
    assert _default_backend() == "gamescope"


def test_default_backend_empty(monkeypatch):
    monkeypatch.setenv("EYESOL8_DEFAULT_BACKEND", "   ")
    assert _default_backend() == "gamescope"


def test_default_backend_invalid(monkeypatch):
    monkeypatch.setenv("EYESOL8_DEFAULT_BACKEND", "tcx")
    with pytest.raises(ValueError, match="'tcx'.*gamescope, xvfb, wlroots"):
        _default_backend()


def test_invalid_default_backend_stops_the_server():
    result = subprocess.run(
        [sys.executable, "-c", "from eyesol8.server import main; main()"],
        env={**os.environ, "EYESOL8_DEFAULT_BACKEND": "tcx"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("eyesol8: unknown default backend 'tcx'")


@needs_xvfb
def test_display_start_uses_the_configured_default_backend(no_leaks):
    async def run():
        params = server_params(EYESOL8_DEFAULT_BACKEND="xvfb")
        async with Client(params, read_timeout_seconds=60) as client:
            await call(client, "display_start", {"command": ["sleep", "60"]})
            listed = (await call(client, "display_list")).structured_content["result"]
            assert [s["backend"] for s in listed] == ["xvfb"]
            unknown = await client.call_tool(
                "display_start", {"command": ["sleep", "60"], "backend": ""}
            )
            assert unknown.is_error and "unknown backend" in unknown.content[0].text

    anyio.run(run)


class RawServer:
    """The server as a plain child process, for tests that kill it or hang up on it."""

    def __init__(self, *prefix: str) -> None:
        self.proc = subprocess.Popen(
            [*prefix, sys.executable, "-c", "from eyesol8.server import main; main()"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.last_id = 0
        params = {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        }
        self.receive(self.send("initialize", params))
        self._write({"method": "notifications/initialized"})

    def _write(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.proc.stdin.flush()

    def send(self, method: str, params: dict) -> int:
        self.last_id += 1
        self._write({"id": self.last_id, "method": method, "params": params})
        return self.last_id

    def receive(self, request_id: int) -> dict:
        for line in self.proc.stdout:
            message = json.loads(line)
            if message.get("id") == request_id:
                return message["result"]
        raise EOFError("the server closed its output")

    def begin(self, tool: str, **args) -> int:
        """Call a tool without waiting for its result."""
        return self.send("tools/call", {"name": tool, "arguments": args})

    def call(self, tool: str, **args) -> dict:
        result = self.receive(self.begin(tool, **args))
        assert not result.get("isError"), result
        return result["structuredContent"]


@pytest.fixture
def raw_server(no_leaks):
    servers = []

    def start(*prefix: str) -> RawServer:
        servers.append(RawServer(*prefix))
        return servers[-1]

    yield start
    for server in servers:
        server.proc.kill()
        server.proc.wait()
        server.proc.stdout.close()
        server.proc.stdin.close()


STUBBORN = ["sh", "-c", "trap '' TERM; echo ready; while :; do sleep 1; done"]


@software_backends
@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP])
def test_signal_stops_every_session(raw_server, backend, signum):
    server = raw_server()
    server.call("display_start", command=["sleep", "60"], backend=backend)
    for _ in range(2):
        server.call("display_start", command=STUBBORN, backend=backend, ready_regex="ready")
    server.proc.send_signal(signum)
    # The MCP SDK's client sends SIGKILL two seconds after SIGTERM.
    assert server.proc.wait(timeout=2) == 128 + signum
    assert session_processes() == {}


def test_signal_that_does_not_wake_the_main_thread_still_ends_the_server():
    # As when it lands just before the main thread starts waiting for input.
    code = """if True:
        import signal, threading, time
        from eyesol8.server import _handle_signals

        def deliver():
            time.sleep(0.2)
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)

        _handle_signals()
        threading.Thread(target=deliver).start()
        time.sleep(30)
    """
    result = subprocess.run([sys.executable, "-c", code], timeout=10, check=False)
    assert result.returncode == 128 + signal.SIGTERM


@needs_xvfb
def test_signal_stops_a_session_that_is_still_starting(raw_server):
    server = raw_server()
    server.begin("display_start", command=["sleep", "60"], backend="xvfb")
    while not session_processes():
        time.sleep(0.001)
    server.proc.send_signal(signal.SIGTERM)
    server.proc.wait(timeout=5)
    assert session_processes() == {}


@needs_xvfb
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("display_input", {"actions": [{"wait": 30_000}]}),
        ("display_query", {"cmd": "tree", "timeout": 30}),
    ],
)
def test_signal_does_not_wait_for_a_running_call(raw_server, tool, args):
    server = raw_server()
    started = server.call("display_start", command=["sleep", "60"], backend="xvfb")
    server.begin(tool, session_id=started["session_id"], **args)
    time.sleep(0.5)
    server.proc.send_signal(signal.SIGTERM)
    server.proc.wait(timeout=2)
    assert session_processes() == {}


@needs_xvfb
def test_signal_during_a_normal_exit_shortens_the_grace_period(raw_server):
    server = raw_server()
    server.call("display_start", command=STUBBORN, backend="xvfb", ready_regex="ready")
    server.proc.stdin.close()
    time.sleep(0.5)  # now in the program's 3 second grace period
    server.proc.send_signal(signal.SIGTERM)
    server.proc.wait(timeout=2)
    assert session_processes() == {}


@needs_xvfb
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("display_wait", {"seconds": 30}),
        ("display_wait", {"log_regex": "never", "timeout": 30}),
        ("display_input", {"actions": [{"wait": 30_000}]}),
        ("display_query", {"cmd": "tree", "timeout": 30}),
    ],
)
def test_disconnect_during_a_call_ends_the_server(raw_server, tool, args):
    server = raw_server()
    started = server.call("display_start", command=["sleep", "60"], backend="xvfb")
    server.begin(tool, session_id=started["session_id"], **args)
    time.sleep(0.5)
    server.proc.stdin.close()
    assert server.proc.wait(timeout=5) == 0
    assert session_processes() == {}


@needs_xvfb
def test_disconnect_while_a_program_gets_ready_ends_the_server(raw_server):
    server = raw_server()
    server.begin("display_start", command=["sleep", "60"], backend="xvfb", ready_seconds=30)
    while "sleep" not in session_processes().values():
        time.sleep(0.01)
    server.proc.stdin.close()
    assert server.proc.wait(timeout=5) == 0
    assert session_processes() == {}


@needs_xvfb
def test_ignored_hangup_stays_ignored(raw_server):
    # nohup starts a program this way so that it outlives its terminal.
    server = raw_server("sh", "-c", "trap '' HUP; exec \"$@\"", "sh")
    server.call("display_start", command=["sleep", "60"], backend="xvfb")
    server.proc.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    assert [s["running"] for s in server.call("display_list")["result"]] == [True]
    server.proc.stdin.close()
    server.proc.wait(timeout=10)
