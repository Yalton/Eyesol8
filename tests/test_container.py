"""The server in its container, started by scripts/eyesol8-container.

The end-to-end tests need Docker and a built image (docker build -t eyesol8 .,
or the one EYESOL8_IMAGE names) and are skipped otherwise. They run on macOS as
well as Linux.
"""

import base64
import io
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from PIL import Image

REPO = Path(__file__).parent.parent
LAUNCHER = REPO / "scripts" / "eyesol8-container"
FIXTURES = Path(__file__).parent / "fixtures"
RED, GREEN = (255, 0, 0), (0, 255, 0)


def _has_image() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = ["docker", "image", "inspect", os.environ.get("EYESOL8_IMAGE", "eyesol8")]
    return subprocess.run(probe, capture_output=True, check=False).returncode == 0


needs_image = pytest.mark.skipif(not _has_image(), reason="needs Docker and the eyesol8 image")


class StdioClient:
    """A minimal MCP client that fails if stdout carries anything but MCP messages."""

    def __init__(self, *dirs: Path) -> None:
        self.proc = subprocess.Popen(
            [LAUNCHER, *dirs],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self._id = 0
        self.request(
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "test", "version": "0"},
        )
        self.send(method="notifications/initialized")

    def send(self, **message) -> None:
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, **params) -> dict:
        self._id += 1
        self.send(id=self._id, method=method, params=params)
        for line in self.proc.stdout:
            message = json.loads(line)
            assert message["jsonrpc"] == "2.0"
            if message.get("id") == self._id:
                return message["result"]
        raise AssertionError("server closed stdout before answering")

    def call(self, tool: str, **arguments) -> dict:
        result = self.request("tools/call", name=tool, arguments=arguments)
        assert not result.get("isError"), result["content"]
        return result

    def screenshot(self, session_id: str, **arguments) -> Image.Image:
        result = self.call("display_screenshot", session_id=session_id, **arguments)
        png = base64.b64decode(result["content"][0]["data"])
        return Image.open(io.BytesIO(png)).convert("RGB")

    def wait_for_color(self, session_id: str, color, timeout: float = 30) -> Image.Image:
        deadline = time.monotonic() + timeout
        while (img := self.screenshot(session_id)).getpixel((5, 5)) != color:
            assert time.monotonic() < deadline, f"(5, 5) is {img.getpixel((5, 5))}, not {color}"
            time.sleep(0.25)
        return img


def containers(project: Path) -> list[str]:
    """Containers, running or not, that mount ``project``."""
    out = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"volume={project}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out.split()


def wait_until_gone(project: Path, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while left := containers(project):
        assert time.monotonic() < deadline, f"containers left behind: {left}"
        time.sleep(0.2)


@pytest.fixture
def project(tmp_path):
    """A folder of this machine holding the Godot scene and the GTK app."""
    folder = tmp_path / "my projects"  # the space is deliberate
    shutil.copytree(FIXTURES / "godot_scene", folder / "scene")
    shutil.copy(FIXTURES / "gtk_app.py", folder)
    yield folder
    try:
        wait_until_gone(folder)
    finally:
        if left := containers(folder):
            subprocess.run(["docker", "rm", "-f", *left], capture_output=True, check=False)


@pytest.fixture
def client(project):
    c = StdioClient(project)
    yield c
    c.proc.stdin.close()
    assert c.proc.wait(timeout=15) == 0


@needs_image
def test_godot_on_the_default_backend(client, project):
    sid = client.call(
        "display_start",
        command=["godot", "--audio-driver", "Dummy", "--path", "scene"],
        cwd=str(project),
        width=640,
        height=360,
    )["structuredContent"]["session_id"]
    sessions = client.call("display_list")["structuredContent"]["result"]
    assert [s["backend"] for s in sessions] == ["xvfb"]

    assert client.wait_for_color(sid, RED).size == (640, 360)
    client.call("display_input", session_id=sid, actions=[{"click": [100, 120]}])
    client.call("display_wait", session_id=sid, log_regex=r"^CLICK \(100\.0, 120\.0\)$")
    client.wait_for_color(sid, GREEN)

    # Files written in the container belong to this user, not to root.
    shot = project / "shot.png"
    client.call("display_screenshot", session_id=sid, save_to=str(shot))
    assert Image.open(shot).convert("RGB").getpixel((5, 5)) == GREEN
    assert shot.stat().st_uid == os.getuid()
    shot.write_bytes(b"")
    shot.unlink()

    logs = client.call("display_logs", session_id=sid)["structuredContent"]["lines"]
    assert any(line.startswith("Godot Engine v4") for line in logs)
    client.call("display_stop", session_id=sid)
    assert client.call("display_list")["structuredContent"]["result"] == []


@needs_image
def test_gtk4_on_wlroots(client, project):
    sid = client.call(
        "display_start",
        command=["python3", str(project / "gtk_app.py")],
        backend="wlroots",
        width=800,
        height=600,
        ready_regex="^GTK ready",
    )["structuredContent"]["session_id"]
    assert client.wait_for_color(sid, RED).size == (800, 600)
    client.call("display_input", session_id=sid, actions=[{"click": [100, 120]}])
    client.call("display_wait", session_id=sid, log_regex=r"^CLICK \(100\.0, 120\.0\) button 1$")
    client.wait_for_color(sid, GREEN)
    client.call("display_stop", session_id=sid)


@needs_image
def test_csharp_godot_project_is_built_in_a_private_copy(client, project):
    source = project / "csharp"
    shutil.copytree(FIXTURES / "godot_csharp", source)
    (source / "obj").mkdir()
    (source / "obj" / "from-the-mac").touch()

    def files() -> dict[str, bytes]:
        return {str(f): f.read_bytes() for f in source.rglob("*") if f.is_file()}

    before = files()
    build_and_run = "ls obj; dotnet build && godot --headless --import && exec godot"
    command = ["project-copy", str(source), "sh", "-c", build_and_run]

    def start() -> str:
        return client.call("display_start", command=command, width=640, height=360)[
            "structuredContent"
        ]["session_id"]

    sid = start()
    client.call("display_wait", session_id=sid, log_regex="^C# ready on .NET 8", timeout=120)
    client.wait_for_color(sid, RED)
    client.call("display_input", session_id=sid, actions=[{"click": [100, 120]}])
    client.call("display_wait", session_id=sid, log_regex=r"^CLICK \(100")
    client.wait_for_color(sid, GREEN)
    logs = client.call("display_logs", session_id=sid)["structuredContent"]["lines"]
    assert "from-the-mac" not in logs
    client.call("display_stop", session_id=sid)
    assert files() == before

    # The next run picks up an edit.
    script = source / "Main.cs"
    script.write_text(script.read_text().replace("C# ready", "C# edited"))
    sid = start()
    client.call("display_wait", session_id=sid, log_regex="^C# edited", timeout=120)


@needs_image
@pytest.mark.parametrize("busy", [False, True], ids=["idle", "during-a-call"])
@pytest.mark.parametrize("ending", ["disconnect", "terminate", "kill"])
def test_nothing_survives_the_client(project, ending, busy):
    client = StdioClient(project)
    try:
        # Ignores SIGTERM, like a hung program.
        sid = client.call(
            "display_start", command=["sh", "-c", "trap '' TERM; while :; do sleep 1; done"]
        )["structuredContent"]["session_id"]
        assert len(containers(project)) == 1
        if busy:
            arguments = {"session_id": sid, "seconds": 600}
            client.send(
                id=99, method="tools/call", params={"name": "display_wait", "arguments": arguments}
            )
            time.sleep(0.5)
        if ending == "disconnect":
            client.proc.stdin.close()
        elif ending == "terminate":
            client.proc.terminate()
        else:
            # The whole group: Docker Desktop's docker command has a child.
            os.killpg(client.proc.pid, signal.SIGKILL)
        wait_until_gone(project)
    finally:
        client.proc.kill()
        client.proc.wait()


@needs_image
def test_container_is_confined(client, project):
    probe = "id -u; grep -E '^(CapEff|NoNewPrivs)' /proc/self/status"
    sid = client.call("display_start", command=["sh", "-c", f"{probe}; echo done; sleep 60"])[
        "structuredContent"
    ]["session_id"]
    client.call("display_wait", session_id=sid, log_regex="^done$")
    lines = client.call("display_logs", session_id=sid)["structuredContent"]["lines"]
    assert lines[0] == str(os.getuid())
    assert "CapEff:\t0000000000000000" in lines
    assert "NoNewPrivs:\t1" in lines


def _launch(*args, **env) -> subprocess.CompletedProcess:
    return subprocess.run(
        [LAUNCHER, *args],
        env={**os.environ, **env},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def test_launcher_refuses_unsafe_folders(tmp_path):
    home = tmp_path / "home"
    for name in (".ssh/keys", "Library", "code"):
        (home / name).mkdir(parents=True)
    (tmp_path / "link").symlink_to(home)
    refused = {
        "/": "contains your home folder",
        tmp_path: "contains your home folder",
        home: "contains your home folder",
        home / "code" / "..": "contains your home folder",
        tmp_path / "link": "contains your home folder",
        home / ".ssh": "may hold credentials",
        home / ".ssh" / "keys": "may hold credentials",
        home / "Library": "may hold credentials",
        home / "missing": "not a folder",
        "code": "not an absolute path",
    }
    for folder, reason in refused.items():
        result = _launch(home / "code", folder, HOME=str(home))
        assert result.returncode == 1, folder
        assert reason in result.stderr, folder
        assert result.stdout == ""
    assert "usage:" in _launch().stderr


def test_launcher_mounts_only_the_given_folders(tmp_path):
    # A stand-in docker that prints the arguments it was run with.
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\n[ "$1" = image ] || printf "%s\\n" "$@"\n')
    fake.chmod(0o755)
    home, one, two = tmp_path / "home", tmp_path / "home" / "one", tmp_path / "two two"
    one.mkdir(parents=True)
    two.mkdir()
    path = f"{fake.parent}:{os.environ['PATH']}"
    args = _launch(one, two, HOME=str(home), PATH=path).stdout.splitlines()
    mounts = [args[i + 1] for i, arg in enumerate(args) if arg == "--mount"]
    assert mounts == [f"type=bind,source={d},target={d}" for d in (one, two)]
    assert args[:2] == ["run", "--rm"]
    assert not {"-v", "--volume", "--privileged", "-t", "--tty"} & set(args)
