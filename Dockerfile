# syntax=docker/dockerfile:1
# Eyesol8 with everything its xvfb and wlroots backends need, for machines that
# cannot run it directly (macOS). Build and start it as README.md describes.
#
# Every input is pinned. To update: pick a newer base tag and digest, move
# DEBIAN_SNAPSHOT to a newer date, and take Godot's checksums from the release's
# SHA512-SUMS.txt.
FROM ghcr.io/astral-sh/uv:0.12.24@sha256:3af4716e991d6956a41e573eab705d0ee08500cd829ed30293eb8472f372c65a AS uv

FROM debian:trixie-20261123-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

# A dated mirror, so every build installs the same package versions. apt checks
# the Debian signatures; only the "this index is old" check is turned off.
ARG DEBIAN_SNAPSHOT=20261215T000000Z
RUN <<EOF
set -eu
cat > /etc/apt/sources.list.d/debian.sources <<SOURCES
Types: deb
URIs: http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}
Suites: trixie trixie-updates
Components: main
Check-Valid-Until: no
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp

Types: deb
URIs: http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}
Suites: trixie-security
Components: main
Check-Valid-Until: no
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
SOURCES
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=5 update
# Line by line: display servers and their tools; GTK 4; software OpenGL and
# Vulkan; libraries Godot loads at run time; fonts; what the next step needs.
apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
    xvfb cage grim wtype \
    python3 python3-gi gir1.2-gtk-4.0 adwaita-icon-theme \
    libgl1-mesa-dri libgl1 libegl1 libgles2 mesa-vulkan-drivers \
    libx11-6 libxcursor1 libxinerama1 libxrandr2 libxi6 libxrender1 libxext6 \
    libxkbcommon0 libxkbcommon-x11-0 libwayland-client0 libwayland-cursor0 \
    libwayland-egl1 libasound2t64 libpulse0 libdbus-1-3 libudev1 \
    fontconfig fonts-dejavu-core \
    ca-certificates curl unzip
rm -rf /var/lib/apt/lists/*
EOF

ARG GODOT_VERSION=4.7.2-stable
ARG GODOT_SHA512_ARM64=dd59918da086bd49bde2f5450b5e567ff8650cbde9abbd7b8f4ca1197ff8c609baa38834666d032deafb47099078d7822279e2a0e06e5665745468f26533e7e2
ARG GODOT_SHA512_AMD64=9aa00f7a605200940bce3027a567b782f49bd8e940dd06ae9e987bd65aee1b1467edd56ed84fcdcbdd44354bf613bdbb4e5d2913e925850368e150c59ed54c65
ARG TARGETARCH
RUN <<EOF
set -eu
case "$TARGETARCH" in
    arm64) arch=arm64 sha512=$GODOT_SHA512_ARM64 ;;
    amd64) arch=x86_64 sha512=$GODOT_SHA512_AMD64 ;;
    *) echo "no Godot build for $TARGETARCH" >&2; exit 1 ;;
esac
name=Godot_v${GODOT_VERSION}_linux.$arch
curl -fsSL --retry 5 -o /tmp/godot.zip \
    "https://github.com/godotengine/godot/releases/download/$GODOT_VERSION/$name.zip"
echo "$sha512  /tmp/godot.zip" | sha512sum -c -
unzip -q /tmp/godot.zip -d /tmp/godot
install -m 755 "/tmp/godot/$name" /usr/local/bin/godot
rm -r /tmp/godot /tmp/godot.zip
EOF

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/eyesol8
COPY . .
RUN UV_PYTHON=/usr/bin/python3 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 \
    uv sync --frozen --no-dev --no-editable

# The container runs as whatever user starts it, so its home must be writable by
# anyone. Xvfb cannot create its socket folder without being root.
RUN install -d -m 1777 /home/eyesol8 /tmp/.X11-unix
ENV HOME=/home/eyesol8 \
    PYTHONUNBUFFERED=1 \
    EYESOL8_DEFAULT_BACKEND=xvfb
WORKDIR /home/eyesol8
USER 1000:1000

# The server exits when its stdin closes, but only once running tool calls end,
# and display_wait can take minutes. So when the client goes away, give the
# server ten seconds to stop its programs, then kill it; the container ends with
# it. The server's own folder stays off PATH: its python3 must not shadow the
# system one for programs.
COPY --chmod=755 <<'EOF' /usr/local/bin/eyesol8-entrypoint
#!/bin/bash
exec 3<&0
exec /opt/eyesol8/.venv/bin/eyesol8 < <(cat <&3; exec >&-; sleep 10; kill -KILL $$) 3<&-
EOF
ENTRYPOINT ["eyesol8-entrypoint"]
