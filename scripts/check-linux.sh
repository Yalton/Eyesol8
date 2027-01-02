#!/usr/bin/env bash
# Check that this Linux machine can run Eyesol8's default backend (gamescope).
#
# Run it after `uv sync`, as the user the server will run as, and over SSH if
# that is how the server will be started: GPU access can differ from a desktop
# login. It installs nothing, needs no root and changes no settings.
# Exits 0 only if every gamescope test ran and passed.
set -u
cd "$(dirname "$0")/.." || exit 1
# Same PATH as the SSH registration command in README.md.
export PATH="$HOME/.local/bin:$PATH"
# Keep the tests' own `uv run` from installing or updating anything.
export UV_NO_SYNC=1 UV_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET EYESOL8_DEFAULT_BACKEND

failed=0
ok() { printf 'ok    %s\n' "$*"; }
bad() { printf 'FAIL  %s\n' "$*"; failed=1; }
finish() {
    if [ "$failed" = 0 ]; then
        echo "RESULT: ready"
    else
        echo "RESULT: not ready"
    fi
    exit "$failed"
}

if [ "$(uname -s)" != Linux ]; then
    bad "this is $(uname -s); run this check on the Linux machine"
    finish
fi

for program in uv gamescope gamescopectl Xwayland godot timeout; do
    if path=$(command -v "$program"); then
        ok "$program: $path"
    else
        bad "$program is not on PATH ($PATH)"
    fi
done
if .venv/bin/python -c 'import eyesol8, pytest' 2>/dev/null; then
    ok "Python environment"
else
    bad "Python environment is missing or incomplete; run 'uv sync' in $PWD"
fi
[ "$failed" = 0 ] || finish

log=$(mktemp "${TMPDIR:-/tmp}/eyesol8-check.XXXXXX") || exit 1

# Let gamescope itself judge the GPU: the Vulkan features it needs differ
# between versions. The marker appears only if it got as far as running a program.
timeout -k 5 30 gamescope --backend headless --xwayland-count 1 \
    -W 640 -H 360 -w 640 -h 360 \
    -- sh -c 'echo "EYESOL8_PROBE display=$DISPLAY"' </dev/null >"$log" 2>&1
sed -i 's/\x1b\[[0-9;]*m//g' "$log"
if grep -q '^EYESOL8_PROBE display=:' "$log"; then
    gpu=$(sed -n "s/.*selecting physical device '\([^']*\)'.*/\1/p" "$log" | head -n 1)
    ok "gamescope starts on the GPU: ${gpu:-name not reported}"
else
    bad "gamescope cannot start on this machine's GPU:"
    grep -iE "selecting physical|doesn't support|failed|error|no (render|primary) node" "$log" |
        tail -n 8 | sed 's/^/        /'
    nodes=$(ls /dev/dri/renderD* 2>/dev/null)
    if [ -z "$nodes" ]; then
        echo "      No GPU render node (/dev/dri/renderD*) exists."
    fi
    for node in $nodes; do
        [ -r "$node" ] && [ -w "$node" ] ||
            echo "      $(id -un) cannot open $node: $(ls -l "$node")"
    done
    echo "      Full output: $log"
    finish
fi

mapfile -t tests < <(grep -l needs_gamescope tests/test_*.py)
echo "      running the gamescope tests (a minute or two)..."
timeout -k 10 600 .venv/bin/python -m pytest -q -rsfE --tb=short -p no:cacheprovider \
    "${tests[@]}" </dev/null >"$log" 2>&1
status=$?
# The same files hold a few Xvfb tests; those may skip, gamescope tests may not.
skipped=$(grep '^SKIPPED' "$log" | grep -v 'Xvfb not on PATH$')
summary=$(tail -n 1 "$log")
if [ "$status" != 0 ]; then
    bad "gamescope tests (exit status $status): $summary"
elif [ -n "$skipped" ]; then
    bad "some gamescope tests were skipped: $summary"
else
    ok "gamescope tests: $summary"
    rm -f "$log"
    finish
fi
grep -E '^(FAILED|ERROR|SKIPPED)' "$log" | cut -c 1-200 | sed 's/^/        /'
echo "      Full output: $log"
finish
