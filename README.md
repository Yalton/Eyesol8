# Eyesol8

Eyesol8 is an MCP server that runs any GUI program or game inside a private, headless display on Linux so AI agents can screenshot, inspect, and drive it without touching your desktop.

```text
MCP client (stdio)
  |  display_start / display_screenshot / display_input / display_query
  v
eyesol8 server
  |-- strips host DISPLAY & WAYLAND_DISPLAY / WAYLAND_SOCKET; mutes audio
  |-- backend: gamescope (GPU) | xvfb (CPU) | wlroots (Wayland)
  |     `-- child program (EYESOL8_SESSION_ID set)
  |           |-- stdout/stderr --> ring buffer (display_logs / display_wait)
  |           `-- optional Godot adapter --> 127.0.0.1:<port> (token auth)
  `-- capture & input: compositor PNG + XTEST or virtual Wayland pointer
```

## Who it is for

Use Eyesol8 when an AI agent needs to launch, visually verify, or drive a desktop application, Wayland-native app (GTK 4, Qt 6), or Godot game on Linux without opening windows on your screen or stealing keyboard and mouse focus.

Do **not** use Eyesol8 when a simpler tool fits: if you only need to automate web pages, use a headless browser (such as Playwright); if the program is a CLI with no graphical output, run it directly.

## Quick start

Prerequisites: Linux, Python 3.12+, [`uv`](https://docs.astral.sh/uv/), and the system binary for at least one display backend:

- **Default (`gamescope`)**: `gamescope` (with `gamescopectl`) and a GPU
- **Software (`xvfb`)**: `Xvfb` (Fedora: `xorg-x11-server-Xvfb`; Debian/Ubuntu: `xvfb`)
- **Wayland (`wlroots`)**: `cage`, `grim`, and `wtype`

Clone and install dependencies:

```bash
git clone https://github.com/Yalton/Eyesol8.git
cd Eyesol8
uv sync
```

> [!NOTE]
> Eyesol8 never falls back to the host display. If a backend's system binary is missing from `PATH`, `display_start` fails with an error naming the missing dependency.

### Connect a client

Register the server over stdio in Claude Code from the repository directory:

```bash
claude mcp add eyesol8 -- uv run --directory "$PWD" eyesol8
```

For other MCP clients that support stdio servers, run the same command (`uv run --directory /path/to/Eyesol8 eyesol8`):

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

## An example

From a connected MCP client, drive the included Godot fixture scene (`tests/fixtures/godot_scene/`) with `display_start`, `display_input`, `display_screenshot`, `display_wait`, and `display_stop`:

```text
display_start(
  command=["godot", "--audio-driver", "Dummy", "--path", "tests/fixtures/godot_scene"],
  width=640,
  height=360,
  ready_regex="Godot Engine",
  ready_frame=True
)
-> {"session_id": "a1b2c3d4e5f6", "display": ":1", "pid": 12345}

# Wait ~2s for the scene past Godot's boot splash, then click and verify.
display_input(
  session_id="a1b2c3d4e5f6",
  actions=[{"click": [100, 100]}]
)
-> 1

display_screenshot(session_id="a1b2c3d4e5f6")
-> image/png (640x360)

display_wait(session_id="a1b2c3d4e5f6", log_regex="CLICK \\(100")
-> "CLICK (100.0, 100.0)"

display_stop(session_id="a1b2c3d4e5f6")
-> {"exit_code": 0, "last_lines": [...]}
```

Use `backend="xvfb"` on machines without a GPU (for Godot, also pass `"--rendering-driver", "opengl3"` in `command`).

## Configuration

Eyesol8 has no configuration file. Options are passed per tool call, and sessions are managed in memory.

### Display backends

Select a backend with `display_start(..., backend="<name>")`:

| Backend | Requirements | Screenshots | Input | Best for |
| --- | --- | --- | --- | --- |
| `gamescope` (default) | `gamescope`, `gamescopectl`, GPU | `gamescopectl screenshot` | XTEST (`python-xlib`) | GPU-accelerated apps and games |
| `xvfb` | `Xvfb` | X11 root window (`XGetImage`) | XTEST (`python-xlib`) | CI and headless machines without a GPU |
| `wlroots` | `cage`, `grim`, `wtype` | `grim -t png -` | `wtype` (keys/text) + built-in Wayland virtual pointer | Wayland-only apps (GTK 4, Qt 6) |

> [!WARNING]
> Under `gamescope`, X11 grabs (`ffmpeg x11grab`, `XGetImage`) return black frames because Gamescope composites client buffers itself. Always capture frames through `display_screenshot`.

### MCP tools

- `display_start(command, cwd, env, width=1280, height=720, ready_regex, ready_seconds, ready_frame=False, backend="gamescope")` — start a program in an isolated display and return `{"session_id", "display", "pid"}`.
- `display_screenshot(session_id, region, scale, save_to, source="compositor")` — return a PNG, optionally cropped to `[x, y, w, h]`, scaled by `(0, 1]`, saved to `save_to`, or captured from the engine adapter (`source="engine"`).
- `display_input(session_id, actions)` — apply ordered actions (`key`, `text`, `move`, `click`, `drag`, `scroll`, `wait`) and return the count applied. A bad action list sends nothing.
- `display_logs(session_id, tail=200, grep, since)` — return recent stdout/stderr lines and a `cursor` for incremental reads.
- `display_wait(session_id, log_regex, seconds, timeout=30)` — sleep `seconds`, then wait up to `timeout` seconds for a matching log line.
- `display_query(session_id, cmd, args, timeout=10)` — send a command to the optional in-process engine adapter and return `{"result": ...}`.
- `display_list()` — list live sessions with command, size, uptime, backend, and running state.
- `display_stop(session_id, grace_seconds=3)` — terminate the program and its display server and return `{"exit_code", "last_lines"}`.

### Sessions and environment

- Host `DISPLAY`, `WAYLAND_DISPLAY`, and `WAYLAND_SOCKET` are unset for child processes.
- Audio is muted by default by setting `PULSE_SERVER` and `PIPEWIRE_REMOTE` to nonexistent paths.
- Every process started inside a session carries `EYESOL8_SESSION_ID`.
- Output is buffered up to 10,000 lines per session.
- Sessions stop automatically after 30 minutes of inactivity or when the MCP server exits.

### Godot adapter (optional)

[`adapters/godot/addons/eyesol8_adapter/`](adapters/godot/addons/eyesol8_adapter/) is a Godot 4 add-on that provides exact viewport screenshots, scene-tree inspection, and `InputMap` actions. Copy or symlink it into your project's `addons/` directory and enable the plugin in **Project Settings > Plugins**, or add the autoload directly:

```ini
[autoload]
Eyesol8Adapter="*res://addons/eyesol8_adapter/eyesol8_adapter.gd"
```

The add-on does nothing unless `EYESOL8_ADAPTER_PORT` is set, so it is safe to ship. Every Eyesol8 session sets `EYESOL8_ADAPTER_PORT=0` and a random `EYESOL8_ADAPTER_TOKEN`; the add-on binds a free port on `127.0.0.1` and prints `EYESOL8_ADAPTER listening on 127.0.0.1:<port>`, which Eyesol8 reads automatically.

It speaks newline-delimited JSON over TCP (`127.0.0.1:<port>`): first `{"hello": "<token>"}`, then `{"id": <int>, "cmd": "<name>", "args": {...}}` requests returning `{"id": <same>, "ok": true, "result": ...}` (or `ok: false` with `error`). Match replies by `id`, since frame-waiting commands can complete out of order.

- `display_screenshot(..., source="engine")` invokes `screenshot` and returns the root viewport after the next drawn frame.
- `display_query` commands: `tree` (`root`, `max_depth`, `details`), `action` (`name`, `frames`), `frame_wait` (`n`), and `time_scale` (`value`).

## Status and known limits

Eyesol8 is early-stage (`0.1.0`) and Linux-only.

- `xvfb` renders in software (Mesa llvmpipe), so a screenshot taken before the program draws returns a black frame immediately instead of waiting.
- `wlroots` sets `GDK_BACKEND`, `QT_QPA_PLATFORM`, and `SDL_VIDEODRIVER` to `wayland` and `MOZ_ENABLE_WAYLAND=1`, supports mouse buttons `1`, `2`, and `3` only, stretches apps to fill the requested `cage` output size, and fails if the session directory's Wayland socket path reaches 108 bytes.
- Keyboard `text` input on `gamescope` and `xvfb` only types characters present on the session's X11 keyboard map.
- `display_start(..., ready_frame=True)` returns as soon as the first frame is drawn; the included Godot fixture scene shows a grey boot splash for about 2 seconds before input works.
- `display_start` does not expose a flag to disable audio muting (`mute_audio=True` is always on via MCP).
- The Godot adapter accepts one TCP client at a time on loopback only.

## Development

```bash
uv sync
uv run pytest
```

Integration tests require `gamescope` and `godot` (for `gamescope` tests), `Xvfb` (for `xvfb` tests), and `cage`, `grim`, `wtype`, plus system `python3` with PyGObject and GTK 4 (for `wlroots` tests); missing-dependency tests skip automatically.

Layout: `src/eyesol8/` (server, sessions, backends, capture, input, adapter client), `adapters/godot/` (Godot 4 add-on), and `tests/` (unit and integration tests, including `tests/fixtures/godot_scene/`).

## License

MIT — see [LICENSE](LICENSE).
