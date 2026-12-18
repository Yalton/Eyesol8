# Eyesol8

An MCP server that runs any program inside a private, headless display so an
agent can screenshot it and drive it with keyboard and mouse input, without
the program ever touching the user's desktop.

Design doc: https://claude.ai/code/artifact/6a92e49f-d9e5-46ce-a4a5-87675ff655a6

## How it works

- Each session runs one program on its own display server (a backend). Host
  `WAYLAND_DISPLAY` / `WAYLAND_SOCKET` are unset and the host `DISPLAY` is never
  forwarded. Every process a session starts has `EYESOL8_SESSION_ID` set.
- The default `gamescope` backend is one
  `gamescope --backend headless --xwayland-count 1` process and needs a GPU.
  Set `EYESOL8_DEFAULT_BACKEND` to `xvfb` or `wlroots` in the server's
  environment to change which backend `display_start` uses when it is called
  without one. Unset or empty means `gamescope`; an unknown name stops the
  server at startup with an error.
- Screenshots come from `gamescopectl screenshot <path>` with
  `GAMESCOPE_WAYLAND_DISPLAY` set to the session's socket. X11 grabs
  (`ffmpeg x11grab`, `XGetImage`) return black frames because Gamescope
  composites client buffers itself.
- The `xvfb` backend (`display_start(..., backend="xvfb")`) runs Xvfb for
  machines without a GPU, such as CI. Programs render in software (Mesa
  llvmpipe), so a Godot game needs `--rendering-driver opengl3`. Screenshots
  read the X root window directly, which works because nothing composites.
  A screenshot taken before the program draws is black, not delayed;
  `ready_frame: true` waits for the program to draw.
- The `wlroots` backend (`backend="wlroots"`) runs the program in a headless
  [cage](https://github.com/cage-kiosk/cage) compositor, for Wayland-native
  apps (GTK4, Qt 6) that will not run under Xwayland. It sets `GDK_BACKEND`,
  `QT_QPA_PLATFORM` and `SDL_VIDEODRIVER` to Wayland and gives cage a private
  `XDG_RUNTIME_DIR`. cage's headless output starts at 1280x720 and Eyesol8
  then sets the requested size through wlr-output-management (cage fills the
  output with the app). Screenshots use `grim`, keys and text use `wtype`, and the mouse uses
  a small built-in Wayland client that keeps one virtual pointer and keyboard
  connected for the whole session; tools that connect per action make the
  compositor drop and re-add the seat's pointer, and the app then ignores the
  next click.
- Input on the `gamescope` and `xvfb` backends is XTEST (python-xlib) on the
  session's `DISPLAY`.

## Requirements

- Linux; on any other system `display_start` returns an error. On a Mac, see
  [Run on a Mac](#run-on-a-mac-in-a-container)
- `gamescope` (with `gamescopectl`) for the default backend
- `Xvfb` for the `xvfb` backend (Fedora: `xorg-x11-server-Xvfb`, Debian/Ubuntu:
  `xvfb`); its tests are skipped when it is missing
- `cage`, `grim` and `wtype` for the `wlroots` backend; its tests also need the
  system `python3` with PyGObject and GTK 4, and are skipped otherwise
- Python 3.12+, `uv`
- Godot 4 on `PATH` as `godot` for the integration tests

## Use from Claude Code

Register the server (stdio), pointing `--directory` at this repo:

```bash
claude mcp add eyesol8 -- uv run --directory /path/to/Eyesol8 eyesol8
```

Tools:

- `display_start(command, cwd, env, width, height, ready_regex, ready_seconds, backend)`
  starts a program in its own headless display and returns `session_id`.
  `backend` is `gamescope`, `xvfb` or `wlroots`; leave it out for the default.
- `display_screenshot(session_id, region, scale, save_to)` returns a PNG.
- `display_input(session_id, actions)` sends keys, text, mouse moves, clicks,
  drags and scrolls, e.g. `[{"key": "ctrl+s"}, {"click": [100, 100]}]`.
- `display_logs(session_id, tail, grep, since)` and
  `display_wait(session_id, log_regex, seconds, timeout)` read the program's output.
- `display_list()` and `display_stop(session_id, grace_seconds)` manage sessions.

## Run on a Mac (in a container)

Eyesol8 needs Linux. On a Mac, `scripts/eyesol8-container` runs the server in a
Linux container instead and passes the MCP traffic through. It needs Docker.

Build the image once, and again after updating this repo:

```bash
docker build -t eyesol8 /path/to/Eyesol8
```

Then register the launcher with the folders that hold your projects, as absolute
paths:

```bash
# Claude Code
claude mcp add --scope user eyesol8 -- /path/to/Eyesol8/scripts/eyesol8-container /path/to/projects
# Codex
codex mcp add eyesol8 -- /path/to/Eyesol8/scripts/eyesol8-container /path/to/projects
```

- **Files.** Each folder is mounted read-write at the same absolute path, so
  agents use their normal paths for `cwd`, programs and `save_to`. Files
  written there belong to you. Nothing else on the Mac is visible; the launcher
  refuses your home folder, anything above it, hidden folders in it, `~/Library`
  and a folder holding the Docker socket. Everything written elsewhere, such as
  `/tmp` or a game's `user://` saves, is gone when the server exits.
- **Lifetime.** Each client gets its own container, removed with everything in
  it when the client disconnects or is killed.
- **Backends.** The image sets `EYESOL8_DEFAULT_BACKEND=xvfb`; `wlroots` also
  works. `gamescope` is not included, because containers on a Mac have no GPU.
- **Programs.** Only programs with a Linux build for the Mac's processor
  (arm64 on Apple silicon) run, not Mac apps. The image has GTK 4 for Python
  (`python3`), Godot 4.7 (`godot`) and the .NET 8 SDK (`dotnet`) for Godot's C#
  projects. For other programs, add their packages to the `Dockerfile`.
- **Speed.** Rendering is in software, so 3D games are slow. Godot's default
  renderer works; `--rendering-driver opengl3` is an option for lighter work.
- **Network.** Programs can reach the internet. `localhost` is the container;
  with Docker Desktop, the Mac is `host.docker.internal`.

The image also builds for amd64 (`--platform linux/amd64`).

### C# Godot projects

A C# project that was built and imported on the Mac runs as it is:
`["godot", "--path", "/path/to/projects/game"]`.

Do not run `dotnet build`, `godot --import` or the Godot editor on a mounted
project folder inside the container. They replace the Mac's `obj` and `.godot`
files with ones holding container paths, and Godot may rewrite the `.csproj` and
add `.import` and `.uid` files. If it happens, build once more on the Mac without
`--no-restore`.

To build in the container, use `project-copy DIR COMMAND...`. It runs the command
in a private copy and leaves `DIR` untouched:

```json
["project-copy", "/path/to/projects/game", "sh", "-c",
 "dotnet build && godot --headless --import && exec godot"]
```

A second call picks up edits and reuses the earlier build. The copy skips `bin`,
`obj` and hidden folders such as `.git`, and is gone when the server exits, as is
anything the program writes into it.

Building needs internet access for NuGet packages. Native add-ons need a Linux
library for the container's processor; many ship only x86_64, so on Apple silicon
Godot reports `GDExtension dynamic library not found` and runs without them.

## Use a Linux machine from a Mac over SSH

Eyesol8 runs only on Linux, but MCP over stdio works through plain `ssh`: the
client on the Mac starts `ssh`, which starts the server on the Linux machine.
Replace `linuxbox` below with your host or `~/.ssh/config` alias.

**Set up the Linux machine once.** Install the programs under
[Requirements](#requirements), then from the Mac:

```bash
ssh linuxbox 'git clone https://github.com/Yalton/Eyesol8 ~/Eyesol8'
ssh linuxbox 'cd ~/Eyesol8 && PATH=$HOME/.local/bin:$PATH uv sync'
ssh linuxbox '~/Eyesol8/scripts/check-linux.sh'
```

The check looks for the required programs, starts gamescope on the GPU, then
runs the gamescope tests and counts a skipped gamescope test as a failure. It installs
nothing, needs no root and changes no settings. It ends with `RESULT: ready` or
`RESULT: not ready` and the reason. Run it over SSH as shown, because GPU access
can differ from a desktop login. If only the GPU part fails, the `xvfb` backend
may still work: put `EYESOL8_DEFAULT_BACKEND=xvfb` before `uv run` below.

**Register it on the Mac.** Keep the single quotes, so that `$HOME` and `~` mean
the Linux machine's:

```bash
# Claude Code
claude mcp add --scope user eyesol8 -- ssh -T -o BatchMode=yes -o ServerAliveInterval=15 linuxbox 'PATH=$HOME/.local/bin:$PATH uv run --directory ~/Eyesol8 eyesol8'

# Codex
codex mcp add eyesol8 -- ssh -T -o BatchMode=yes -o ServerAliveInterval=15 linuxbox 'PATH=$HOME/.local/bin:$PATH uv run --directory ~/Eyesol8 eyesol8'
```

- **Login:** `BatchMode` means ssh never prompts, so log in with a key and
  connect once by hand first to accept the host key.
- **Clean output:** stdout must carry only MCP messages. `ssh linuxbox true | wc -c`
  should print `0`; if not, stop your shell startup files from printing in
  non-interactive shells.
- **Finding programs:** a command run through ssh often lacks `~/.local/bin`,
  where `uv` is usually installed, so the registration adds it. Programs you
  start, such as `godot`, are looked up on that same `PATH`; add other folders
  there or use absolute paths.
- **Paths:** `command`, `cwd` and `save_to` are paths on the Linux machine. The
  project must be there too (clone or `rsync` it); files on the Mac are not
  visible. Screenshots still come back to the client as images.
- **Dropped connections:** sessions do not survive a reconnect. When the client
  exits or `ssh` dies, the server stops its programs and exits; a tool call in
  progress finishes first. If the network vanishes without closing the
  connection (a sleeping laptop, lost Wi-Fi), a default SSH server may not
  notice for hours. Idle sessions still stop after 30 minutes. To clean up in
  about a minute, an administrator can add this to the Linux machine's
  `sshd_config` and reload sshd:

  ```
  ClientAliveInterval 15
  ClientAliveCountMax 3
  ```

## Godot adapter (optional)

`adapters/godot/addons/eyesol8_adapter/` is a Godot 4 add-on that gives agents
exact engine frames, the scene tree and InputMap actions. Copy (or symlink) it
into your project's `addons/` and either enable it under Project Settings >
Plugins or add the autoload yourself:

```ini
[autoload]
Eyesol8Adapter="*res://addons/eyesol8_adapter/eyesol8_adapter.gd"
```

It does nothing unless `EYESOL8_ADAPTER_PORT` is set, so it is safe to ship.
Every Eyesol8 session sets `EYESOL8_ADAPTER_PORT=0` and
`EYESOL8_ADAPTER_TOKEN` (a random secret) for its program. Port 0 makes the
add-on pick a free port itself; it then prints
`EYESOL8_ADAPTER listening on 127.0.0.1:<port>`, which Eyesol8 reads from the
program's output.

Agents use it through `display_query(session_id, cmd, args)` and
`display_screenshot(..., source="engine")`.

### Protocol

Newline-delimited JSON over TCP on `127.0.0.1:$EYESOL8_ADAPTER_PORT`, one UTF-8
JSON object per line, one client at a time.

1. The client's first line is `{"hello": "<EYESOL8_ADAPTER_TOKEN>"}`. The
   adapter replies `{"ok": true, "engine": "<version>"}`, or
   `{"ok": false, "error": "bad hello"}` and closes the connection.
2. Each request is `{"id": <int>, "cmd": "<name>", "args": {...}}`. Each gets
   exactly one reply, `{"id": <same>, "ok": true, "result": ...}` or
   `{"id": <same>, "ok": false, "error": "<message>"}`. Commands that wait for
   frames can make replies arrive out of order; match them by `id`.

| `cmd` | `args` | `result` |
|---|---|---|
| `screenshot` | none | `{"png": <base64>, "width", "height"}`: the root viewport after the next drawn frame |
| `tree` | `root` (node path, default `/root`), `max_depth` (default 32), `details` (bool) | list of `{"path", "name", "type"}`, depth first; with `details`, CanvasItems add `visible` and 2D/3D/Control nodes add global `position` |
| `action` | `name` (InputMap action), `frames` (default 1) | `true` once the action has been pressed, held for `frames` frames and released (sent as `InputEventAction`, so `_input` and `Input.is_action_pressed` both see it) |
| `frame_wait` | `n` (default 1) | `Engine.get_process_frames()` after `n` frames |
| `time_scale` | `value` (optional) | the previous `Engine.time_scale`; sets it when `value` is given |

Unknown commands, unknown actions and missing nodes return `ok: false`.

## Sessions

Sessions idle for 30 minutes are stopped, and all sessions stop when the server
exits, including on SIGTERM and SIGHUP (not SIGKILL, which it cannot catch). Pass `ready_frame: true` to `display_start` to wait until the program
has drawn its first frame. It fails after 30 seconds without a window. On
`gamescope`, screenshots wait for that frame anyway; on `wlroots`,
`ready_frame` does not wait yet. A Godot game shows its scene about 2s after
start, and input sent earlier is lost.

`display_start` fails, with the last log lines, if the program cannot be
executed (exit code 126 or 127 right after launch). A program that starts and
then exits, even at once, is not a start error.

## Layout

- `src/eyesol8/` — package
- `tests/fixtures/godot_scene/` — 640x360 Godot scene used by integration tests:
  red background, a moving white circle; any key toggles red/blue and prints
  `KEY <name>`, a mouse click turns it green and prints `CLICK (x, y)`.
- `tests/fixtures/spike_xtest.py` — the original spike's XTEST input script.

## Development

```bash
uv sync
uv run pytest
```

`tests/test_container.py` checks the container end to end, on a Mac too. Those
tests are skipped until the `eyesol8` image is built, and test the image as it
was last built.

Tests skip when a program they need is missing. CI installs everything except
gamescope, which needs a GPU, and the `eyesol8` image. Its pytest run names
those two as the only allowed skips (`--only-skip`) and fails on any other. The
gamescope and container tests therefore run only on a machine set up for them.

Work is tracked in beads (`bd ready`).

## License

Eyesol8 is available under the [MIT License](LICENSE).
