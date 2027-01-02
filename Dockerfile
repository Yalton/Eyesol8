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
    fontconfig fonts-dejavu-core libicu76 \
    ca-certificates curl unzip rsync
rm -rf /var/lib/apt/lists/*
EOF

# The .NET SDK that Godot's C# projects build with. Checksums are from the
# release's releases.json.
ARG DOTNET_SDK_VERSION=8.0.428
ARG DOTNET_SHA512_ARM64=bcc10091e404baaec01d538be8bd7125a33a8338594a6a795b1036128ace747a450d3f1482f16210b6a7ee937b911488676109156ec2c905ce31030badb1b0f2
ARG DOTNET_SHA512_AMD64=33212bb99a2bf003973d41106c7e8fe94208a12958ff601d4a476be379403c85a7dc9183a6ec64dfb44ded7102965be09f35add1758e68e9251bae7891d7b7bf
ARG TARGETARCH
RUN <<EOF
set -eu
case "$TARGETARCH" in
    arm64) arch=arm64 sha512=$DOTNET_SHA512_ARM64 ;;
    amd64) arch=x64 sha512=$DOTNET_SHA512_AMD64 ;;
    *) echo "no .NET SDK for $TARGETARCH" >&2; exit 1 ;;
esac
curl -fsSL --retry 5 -o /tmp/dotnet.tar.gz \
    "https://builds.dotnet.microsoft.com/dotnet/Sdk/$DOTNET_SDK_VERSION/dotnet-sdk-$DOTNET_SDK_VERSION-linux-$arch.tar.gz"
echo "$sha512  /tmp/dotnet.tar.gz" | sha512sum -c -
mkdir /opt/dotnet
tar -xzf /tmp/dotnet.tar.gz -C /opt/dotnet --no-same-owner
rm /tmp/dotnet.tar.gz
ln -s /opt/dotnet/dotnet /usr/local/bin/dotnet
EOF

# The .NET edition, which also runs projects without C#. Its editor rewrites the
# Godot.NET.Sdk version in a project's .csproj to its own, so use the version the
# projects use rather than the newest patch release.
ARG GODOT_VERSION=4.7-stable
ARG GODOT_SHA512_ARM64=af66eb5a7323932214ff00f1cd64aac03305b9120f67902ad84d0298e49611da23c60e1a7bae6139af2f3f57e88d7265b79ec373d96a327b9bf534183e5b2394
ARG GODOT_SHA512_AMD64=9229f25e9292ff125318ebf9d182c6eef1da8cea78bc9325ee5ac1e679f50ebc1e1bd3b9564bf5c8918b39f9a5ec4fca555efba280a64fd72d3921b488ab7414
RUN <<EOF
set -eu
case "$TARGETARCH" in
    arm64) arch=arm64 sha512=$GODOT_SHA512_ARM64 ;;
    amd64) arch=x86_64 sha512=$GODOT_SHA512_AMD64 ;;
    *) echo "no Godot build for $TARGETARCH" >&2; exit 1 ;;
esac
name=Godot_v${GODOT_VERSION}_mono_linux
curl -fsSL --retry 5 -o /tmp/godot.zip \
    "https://github.com/godotengine/godot/releases/download/$GODOT_VERSION/${name}_$arch.zip"
echo "$sha512  /tmp/godot.zip" | sha512sum -c -
unzip -q /tmp/godot.zip -d /tmp/godot
mv "/tmp/godot/${name}_$arch" /opt/godot
ln -s "/opt/godot/$name.$arch" /usr/local/bin/godot
rm -r /tmp/godot /tmp/godot.zip
EOF

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/eyesol8
COPY . .
RUN UV_PYTHON=/usr/bin/python3 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 \
    uv sync --frozen --no-dev --no-editable

COPY --chmod=755 <<'EOF' /usr/local/bin/project-copy
#!/bin/bash
# Run a command in a private copy of a project, so that building or importing it
# here leaves the original folder, with its own bin, obj and .godot, untouched.
#
# Usage: project-copy DIR COMMAND [ARG...]
#
# Later calls bring the same copy up to date and keep what was built in it.
set -euo pipefail
(($# > 1)) || { echo "usage: project-copy DIR COMMAND [ARG...]" >&2; exit 2; }
src=$(cd "$1" && pwd)
shift
copy=$HOME/copies$src
# Build output belongs to the machine that made it. Hidden folders are mostly
# version control and agent worktrees, which can be larger than the project.
filters=(--exclude=.git --exclude=/.godot/mono --include=/.godot/ --include=/.config/
    '--exclude=/.*/' '--filter=protect *.import' '--filter=protect *.uid')
while IFS= read -r -d '' project; do
    dir=${project#"$src"}
    filters+=("--exclude=${dir%/*}/bin/" "--exclude=${dir%/*}/obj/")
done < <(find "$src" -path '*/.*' -prune -o -name '*.csproj' -print0)
# The import cache is only worth copying the first time.
[[ ! -d $copy/.godot ]] || filters=(--exclude=/.godot "${filters[@]}")
mkdir -p "$copy"
rsync -a --delete "${filters[@]}" "$src/" "$copy/"
cd "$copy"
exec "$@"
EOF

# The container runs as whatever user starts it, so its home must be writable by
# anyone. Xvfb cannot create its socket folder without being root.
# The entrypoint adds that user to /etc/passwd, so it must be writable too; the
# container has one user and cannot gain privileges, so this gives nothing away.
RUN install -d -m 1777 /home/eyesol8 /tmp/.X11-unix && chmod 666 /etc/passwd
# The last two .NET settings stop `dotnet build` from leaving compiler processes
# behind; after building a large game they hold gigabytes.
ENV HOME=/home/eyesol8 \
    DOTNET_ROOT=/opt/dotnet \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1 \
    UseSharedCompilation=false \
    MSBUILDDISABLENODEREUSE=1 \
    PYTHONUNBUFFERED=1 \
    EYESOL8_DEFAULT_BACKEND=xvfb
WORKDIR /home/eyesol8
USER 1000:1000

# The server exits by itself when its stdin closes. In case it hangs, it is killed
# ten seconds later, and the container ends with it. The server's own folder stays
# off PATH: its python3 must not shadow the system one for programs.
COPY --chmod=755 <<'EOF' /usr/local/bin/eyesol8-entrypoint
#!/bin/bash
# .NET fails for a user without a name.
getent passwd "$(id -u)" >/dev/null ||
    echo "eyesol8:x:$(id -u):$(id -g)::$HOME:/bin/bash" >>/etc/passwd
exec 3<&0
exec /opt/eyesol8/.venv/bin/eyesol8 < <(cat <&3; exec >&-; sleep 10; kill -KILL $$) 3<&-
EOF
ENTRYPOINT ["eyesol8-entrypoint"]
