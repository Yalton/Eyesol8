# Eyesol8

Eyesol8 is an MCP server that runs any Linux GUI program or game in a private, headless display, so an AI agent can screenshot it and drive it with keyboard and mouse without touching your desktop.

```text
MCP client (stdio)
  |  display_start / display_screenshot / display_input / ...
  v
eyesol8 server
  `-- session: one display server running one program
        |-- backend: gamescope (GPU) | xvfb (software) | wlroots (Wayland)
        |-- screenshots and input go through this display, never the host's
        |-- stdout/stderr --> display_logs / display_wait
        `-- optional Godot add-on <-- display_query
```

## Who it is for

Use Eyesol8 when an agent has to launch, look at and operate a desktop application, a Wayland-native app (GTK 4, Qt 6) or a Godot game without opening windows on your screen or taking your keyboard and mouse.

Use something simpler when it fits: a headless browser such as Playwright for web pages, or a plain shell for programs without a GUI.

## Quick start

The server needs Linux. From a Mac, [run it in a container](#run-on-a-mac-in-a-container) or [on a Linux machine over SSH](#use-a-linux-machine-from-a-mac-over-ssh).

On Linux, install Python 3.12+, [`uv`](https://docs.astral.sh/uv/) and the programs for at least one backend:

- **`gamescope`** (default): `gamescope` with `gamescopectl`, and a GPU
- **`xvfb`**: `Xvfb` (Fedora: `xorg-x11-server-Xvfb`; Debian/Ubuntu: `xvfb`)
- **`wlroots`**: `cage`, `grim` and `wtype`

Then clone the repository and register the server with your client, here Claude Code:

```bash
git clone https://github.com/Yalton/Eyesol8.git
cd Eyesol8
uv sync
claude mcp add eyesol8 -- uv run --directory "$PWD" eyesol8
```

Other clients that start stdio servers need the same command:

```json
{
  "mcpServers": {
    "eyesol8": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/Eyesol8", "eyesol8"]
    }
  }
}
```

### Run on a Mac (in a container)

`scripts/eyesol8-container` runs the server in a Linux container and passes the MCP traffic through. It needs Docker. Build the image once, and again after updating this repository:

```bash
docker build -t eyesol8 /path/to/Eyesol8
```

Then register the launcher with the folders that hold your projects, as absolute paths:

```bash
# Claude Code
claude mcp add --scope user eyesol8 -- /path/to/Eyesol8/scripts/eyesol8-container /path/to/projects
# Codex
codex mcp add eyesol8 -- /path/to/Eyesol8/scripts/eyesol8-container /path/to/projects
```

- **Files.** Each folder is mounted read-write at the same absolute path, so `cwd`, programs and `save_to` use their normal paths, and files written there belong to you. Nothing else on the Mac is visible. The launcher refuses your home folder, anything above it, hidden folders in it, `~/Library` and a folder holding the Docker socket. Everything written elsewhere, such as `/tmp` or a game's `user://` saves, is gone when the server exits.
- **Lifetime.** Each client gets its own container, removed with everything in it when the client disconnects or is killed.
- **Backends.** The image sets `EYESOL8_DEFAULT_BACKEND=xvfb`; `wlroots` also works. `gamescope` is not included, because containers on a Mac have no GPU.
- **Programs.** Only programs with a Linux build for the Mac's processor (arm64 on Apple silicon) run, not Mac apps. The image has GTK 4 for Python (`python3`), Godot 4.7 (`godot`) and the .NET 8 SDK (`dotnet`). For other programs, add their packages to the `Dockerfile`.
- **Speed.** Rendering is in software, so 3D games are slow. Godot's default renderer works; `--rendering-driver opengl3` is an option for lighter work.
- **Network.** Programs can reach the internet. `localhost` is the container; with Docker Desktop, the Mac is `host.docker.internal`.

The image also builds for amd64 (`--platform linux/amd64`).

#### C# Godot projects

A C# project that was built and imported on the Mac runs as it is: `["godot", "--path", "/path/to/projects/game"]`.

Do not run `dotnet build`, `godot --import` or the Godot editor on a mounted project folder inside the container. They replace the Mac's `obj` and `.godot` files with ones holding container paths, and Godot may rewrite the `.csproj` and add `.import` and `.uid` files. If it happens, build once more on the Mac without `--no-restore`.

To build in the container, use `project-copy DIR COMMAND...`. It runs the command in a private copy and leaves `DIR` untouched:

```json
["project-copy", "/path/to/projects/game", "sh", "-c",
 "dotnet build && godot --headless --import && exec godot"]
```

A second call picks up edits and reuses the earlier build. The copy skips `bin`, `obj` and hidden folders such as `.git`, and is gone when the server exits, as is anything the program writes into it.

Building needs internet access for NuGet packages. Native add-ons need a Linux library for the container's processor; many ship only x86_64, so on Apple silicon Godot reports `GDExtension dynamic library not found` and runs without them.

### Use a Linux machine from a Mac over SSH

MCP over stdio works through plain `ssh`: the client on the Mac starts `ssh`, which starts the server on the Linux machine. Replace `linuxbox` with your host or `~/.ssh/config` alias.

**Set up the Linux machine once.** Install `uv`, `gamescope`, `Xwayland` and Godot 4 (as `godot`, for the check) there, then from the Mac:

```bash
ssh linuxbox 'git clone https://github.com/Yalton/Eyesol8 ~/Eyesol8'
ssh linuxbox 'cd ~/Eyesol8 && PATH=$HOME/.local/bin:$PATH uv sync'
ssh linuxbox '~/Eyesol8/scripts/check-linux.sh'
```

The check looks for the required programs, starts gamescope on the GPU, then runs the gamescope tests and counts a skipped one as a failure. It installs nothing, needs no root and changes no settings. It ends with `RESULT: ready`, or with the reason and `RESULT: not ready`. Run it over SSH as shown, because GPU access can differ from a desktop login. If only the GPU part fails, the `xvfb` backend may still work: put `EYESOL8_DEFAULT_BACKEND=xvfb` before `uv run` below.

**Register it on the Mac.** Keep the single quotes, so that `$HOME` and `~` mean the Linux machine's:

```bash
# Claude Code
claude mcp add --scope user eyesol8 -- ssh -T -o BatchMode=yes -o ServerAliveInterval=15 linuxbox 'PATH=$HOME/.local/bin:$PATH uv run --directory ~/Eyesol8 eyesol8'
# Codex
codex mcp add eyesol8 -- ssh -T -o BatchMode=yes -o ServerAliveInterval=15 linuxbox 'PATH=$HOME/.local/bin:$PATH uv run --directory ~/Eyesol8 eyesol8'
```

- **Login.** `BatchMode` means ssh never prompts, so log in with a key and connect once by hand first to accept the host key.
- **Clean output.** stdout must carry only MCP messages. `ssh linuxbox true | wc -c` should print `0`; if not, stop your shell startup files from printing in non-interactive shells.
- **Finding programs.** A command run through ssh often lacks `~/.local/bin`, where `uv` is usually installed, so the registration adds it. Programs you start, such as `godot`, are looked up on that same `PATH`; add other folders there or use absolute paths.
- **Paths.** `command`, `cwd` and `save_to` are paths on the Linux machine. The project must be there too (clone or `rsync` it); files on the Mac are not visible. Screenshots still come back to the client as images.
- **Dropped connections.** Sessions do not survive a reconnect. When the client exits or `ssh` dies, the server stops its programs and exits, even during a tool call. If the network vanishes without closing the connection (a sleeping laptop, lost Wi-Fi), a default SSH server may not notice for hours; idle sessions still stop after 30 minutes. To clean up in about a minute, an administrator can add this to the Linux machine's `sshd_config` and reload sshd:

  ```text
  ClientAliveInterval 15
  ClientAliveCountMax 3
  ```

## An example

These calls run the Godot scene in `tests/fixtures/godot_scene/`, click it and look at the result. The scene is red and turns green when clicked. `#` lines are comments.

```text
# ready_seconds lets Godot's splash screen pass; input sent earlier is lost.
display_start(
  command=["godot", "--audio-driver", "Dummy", "--path", "tests/fixtures/godot_scene"],
  cwd="/path/to/Eyesol8", width=640, height=360,
  ready_frame=true, ready_seconds=3
)
-> {"session_id": "f830dc1879ce", "display": ":1", "pid": 12345}

display_input(session_id="f830dc1879ce", actions=[{"click": [100, 120]}])
-> 1

display_wait(session_id="f830dc1879ce", log_regex="^CLICK")
-> "CLICK (100.0, 120.0)"

display_screenshot(session_id="f830dc1879ce")
-> a 640x360 PNG: a white circle on green

display_stop(session_id="f830dc1879ce")
-> {"exit_code": 143, "last_lines": [...]}
```

Exit code 143 means the program ended on the SIGTERM that `display_stop` sends.

## Configuration

There is no configuration file. Options are arguments of each call, plus one environment variable of the server:

- `EYESOL8_DEFAULT_BACKEND`: the backend `display_start` uses when it is called without one. Unset or empty means `gamescope`. An unknown name stops the server at startup with an error.

### Backends

| Backend | Screenshots | Input | Best for |
| --- | --- | --- | --- |
| `gamescope` | `gamescopectl screenshot` | XTEST | GPU-rendered apps and games |
| `xvfb` | X root window | XTEST | CI and machines without a GPU |
| `wlroots` | `grim` | `wtype` for keys and text, a built-in virtual pointer for the mouse | Wayland-only apps |

On `xvfb`, programs render in software (Mesa llvmpipe), and a Godot game needs `--rendering-driver opengl3` unless a software Vulkan driver is installed, as in the container image. `wlroots` runs the program in [cage](https://github.com/cage-kiosk/cage) and tells GTK, Qt, SDL and Firefox to use Wayland.

### Tools

- `display_start(command, cwd, env, width=1280, height=720, ready_regex, ready_seconds, ready_frame=false, backend)` starts a program and returns `session_id`, `display` and `pid`. It can wait for the first frame, then `ready_seconds`, then a log line matching `ready_regex`; the frame and the log line get 30 seconds each, and running out of time stops the session with an error.
- `display_screenshot(session_id, region, scale, save_to, source="compositor")` returns a PNG. `region` is `[x, y, w, h]`, `scale` is above 0 and at most 1, and `save_to` also writes the file.
- `display_input(session_id, actions)` applies actions in order and returns how many: `{"key": "ctrl+s"}`, `{"text": "hello"}`, `{"move": [x, y]}`, `{"click": [x, y], "button": 1}`, `{"drag": [[x1, y1], [x2, y2]], "button": 1}`, `{"scroll": dy}` (positive is down) and `{"wait": ms}`. A bad list sends nothing.
- `display_logs(session_id, tail=200, grep, since)` returns output `lines` and a `cursor`; pass the cursor back as `since` to get only newer lines. The last 10,000 lines are kept.
- `display_wait(session_id, log_regex, seconds, timeout=30)` waits `seconds`, then for a matching log line.
- `display_query(session_id, cmd, args, timeout=10)` sends a command to the [Godot add-on](#godot-add-on-optional).
- `display_list()` lists live sessions.
- `display_stop(session_id, grace_seconds=3)` stops the program and its display, and returns `exit_code` and `last_lines`.

### Sessions

- The host's `DISPLAY`, `WAYLAND_DISPLAY` and `WAYLAND_SOCKET` are never passed on. A missing backend program is an error naming it; there is no fallback to the host display.
- Audio is muted by pointing `PULSE_SERVER` and `PIPEWIRE_REMOTE` at nothing. Values in `env` override that.
- Every process a session starts has `EYESOL8_SESSION_ID` set.
- A program that cannot be executed (exit code 126 or 127 right after launch) makes `display_start` fail with its last log lines. A program that starts and then exits, even at once, is not a start error.
- A session stops after 30 minutes without a call that uses it. All sessions stop when the client disconnects and when the server gets SIGTERM or SIGHUP. SIGKILL cannot be caught, so it can leave programs running.

### Godot add-on (optional)

[`adapters/godot/addons/eyesol8_adapter/`](adapters/godot/addons/eyesol8_adapter/) is a Godot 4 add-on that gives agents exact engine frames, the scene tree and InputMap actions. Copy or symlink it into your project's `addons/`, then enable it under **Project Settings > Plugins** or add the autoload yourself:

```ini
[autoload]
Eyesol8Adapter="*res://addons/eyesol8_adapter/eyesol8_adapter.gd"
```

Use `display_screenshot(..., source="engine")` for the root viewport after the next drawn frame, and `display_query` for the rest:

| `cmd` | `args` | `result` |
| --- | --- | --- |
| `tree` | `root` (default `/root`), `max_depth` (default 32), `details` | list of `path`, `name` and `type`; `details` adds `visible` and `position` where a node has them |
| `action` | `name`, `frames` (default 1) | `true` after pressing the action for `frames` frames |
| `frame_wait` | `n` (default 1) | the process frame count after `n` frames |
| `time_scale` | `value` (optional) | the previous `Engine.time_scale`; `value` sets a new one |

The add-on does nothing unless `EYESOL8_ADAPTER_PORT` is set, so it is safe to ship. Every session sets it to `0`, along with a random `EYESOL8_ADAPTER_TOKEN`. The add-on then picks a free port on `127.0.0.1` and prints `EYESOL8_ADAPTER listening on 127.0.0.1:<port>`, which Eyesol8 reads.

The protocol is one JSON object per line over TCP, one client at a time. The first line is `{"hello": "<token>"}`. Each request `{"id": 1, "cmd": "tree", "args": {}}` gets one reply with the same `id` and either `"ok": true` and `result`, or `"ok": false` and `error`. Replies can arrive out of order.

## Status and known limits

Eyesol8 is at version 0.1.0.

- It runs programs only on Linux. Elsewhere the server starts, but `display_start` returns an error naming the system.
- Only the display is private. Programs run as your user, with your files and network, unless you use the container.
- `ready_frame` waits for a drawn frame on `gamescope` and `xvfb`, and fails if no window appears within 30 seconds. On `wlroots` it does not wait.
- A first frame can be a splash screen. A Godot game takes about 2 seconds to show its scene.
- On `xvfb` and `wlroots`, a screenshot taken before the program draws is blank. On `gamescope` it waits for the first frame.
- On `gamescope`, X11 grabs such as `ffmpeg x11grab` return black frames. Use `display_screenshot`.
- On `gamescope` and `xvfb`, `text` can only type characters on the session's keyboard map.
- On `wlroots`, only mouse buttons 1, 2 and 3 work, and sizes other than 1280x720 need a recent cage; the one in Ubuntu 24.04 is too old.

## Development

```bash
uv sync
uv run pytest
```

Tests skip when a program they need is missing: `gamescope`, `godot`, `Xvfb`, the `wlroots` programs, or the system `python3` with PyGObject and GTK 4. `tests/test_container.py` tests the `eyesol8` image as it was last built, on a Mac too, and skips without it.

CI has everything except gamescope, which needs a GPU, and the image. Its display tests name those two as the only allowed skips (`--only-skip`) and fail on any other, so run the gamescope and container tests on a machine set up for them.

The package is in `src/eyesol8/`, the Godot add-on in `adapters/godot/`, and the scenes and apps the tests run in `tests/fixtures/`.

## License

Eyesol8 is available under the [MIT License](LICENSE).
