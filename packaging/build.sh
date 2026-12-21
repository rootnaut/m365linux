#!/usr/bin/env bash
# Builds the native packages (.deb, .rpm, Arch .pkg.tar.zst), an AppImage and a portable .tar.gz into dist/.
# The app needs Python 3.12 and PySide6 6.12 exactly, which most distributions do not ship, so every
# package carries its own standalone Python in /opt/m365linux (the same approach as Chrome or VS Code).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml")
TOOLS="$ROOT/tools"   # git-ignored download cache
DIST="$ROOT/dist"
APPDIR="$ROOT/build/m365linux"   # becomes /opt/m365linux

PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261124/cpython-3.12.16%2B20261124-x86_64-unknown-linux-gnu-install_only.tar.gz"
PY_SHA=6774c7f49ee21c1723f7ac91961a5bf9f3ee3ae6e4d82ff58bd358958b546461
NFPM_URL="https://github.com/goreleaser/nfpm/releases/download/v2.49.0/nfpm_2.49.0_Linux_x86_64.tar.gz"
NFPM_SHA=2afaa5ffb5e3493402e31e7c67a5a1fb42133e3f66fc315ca0051934125561c7
AIT_URL="https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
AIT_SHA=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
RUNTIME_URL="https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
RUNTIME_SHA=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

fetch() {  # url sha256 file: download once; a file whose hash does not match is deleted, never used
    if [ ! -f "$3" ]; then curl -fsSL --retry 3 -o "$3.part" "$1" && mv "$3.part" "$3"; fi
    echo "$2  $3" | sha256sum -c --quiet - || { rm -f "$3"; echo "checksum mismatch: $3" >&2; exit 1; }
}

mkdir -p "$TOOLS" "$DIST"
fetch "$PY_URL" "$PY_SHA" "$TOOLS/python-3.12.tar.gz"
fetch "$NFPM_URL" "$NFPM_SHA" "$TOOLS/nfpm.tar.gz"
fetch "$AIT_URL" "$AIT_SHA" "$TOOLS/appimagetool"
fetch "$RUNTIME_URL" "$RUNTIME_SHA" "$TOOLS/appimage-runtime"
tar -xzf "$TOOLS/nfpm.tar.gz" -C "$TOOLS" nfpm
chmod +x "$TOOLS/appimagetool"

echo "==> staging /opt/m365linux ($VERSION)"
rm -rf "$ROOT/build" && mkdir -p "$APPDIR"
tar -xzf "$TOOLS/python-3.12.tar.gz" -C "$APPDIR"   # unpacks to python/
PY="$APPDIR/python/bin/python3"
"$PY" -m pip install -q --no-cache-dir --no-compile --disable-pip-version-check --require-hashes -r "$ROOT/requirements.txt"
"$PY" -m pip install -q --no-cache-dir --no-compile --disable-pip-version-check --no-deps "$ROOT"
"$PY" -m pip uninstall -q -y pip
# Only what runs: no headers, test suites, tkinter or idle.
L="$APPDIR/python/lib"
rm -rf "$APPDIR/python/include" "$APPDIR/python/share" "$APPDIR/python/bin/"{idle3,pydoc3}* \
       "$L/python3.12/"{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$L/"{libtcl,libtk,tcl,tk,itcl,thread}* \
       "$APPDIR/python/bin/"{2to3,pyside6-,shiboken6-}* "$L/python3.12/site-packages/PySide6/scripts"  # Qt dev tools
find "$APPDIR" -name __pycache__ -prune -exec rm -rf {} +
# /opt is read-only for the user, so byte-code is built here; unchecked-hash: valid whatever mtime the package sets.
"$PY" -m compileall -q -j0 --invalidation-mode unchecked-hash -s "$APPDIR" -p /opt/m365linux "$L" >/dev/null
install -m 0755 "$ROOT/packaging/m365linux.sh" "$APPDIR/m365linux"
install -D -m 0644 "$ROOT/packaging/apparmor/m365linux" "$APPDIR/apparmor/m365linux"
install -m 0644 "$ROOT/LICENSE" "$APPDIR/LICENSE"

echo "==> packaging"
rm -f "$DIST/"m365linux*"$VERSION"*
# H.264 engine (ADR-0017): packaging/build-engine.sh leaves a Qt WebEngine that uses this system's FFmpeg and
# OpenH264. Only the .deb gets it, depending on exactly those libraries; the other formats keep the wheel's engine.
OVERLAY="$TOOLS/engine/overlay/PySide6"
# File names carry the plain version; the packages keep their revision 1 inside, as nfpm sets it.
target() { case $1 in deb) echo "m365linux_${VERSION}_amd64.deb" ;; rpm) echo "m365linux-$VERSION.x86_64.rpm" ;;
    archlinux) echo "m365linux-$VERSION-x86_64.pkg.tar.zst" ;; esac; }
for fmt in rpm archlinux $([ -d "$OVERLAY" ] || echo deb); do
    (cd "$ROOT" && VERSION="$VERSION" "$TOOLS/nfpm" package -f packaging/nfpm.yaml -p "$fmt" -t "$DIST/$(target "$fmt")")
done
# AppImage: the same tree; the launcher doubles as AppRun. No AppArmor profile can match its changing mount
# path, so on Ubuntu 23.10+ the sandbox cannot start from it: the deb or snap is the package for Ubuntu.
APPIMG="$ROOT/build/AppDir"
cp -a "$APPDIR" "$APPIMG"
ln -s m365linux "$APPIMG/AppRun"
install -m 0644 "$ROOT/packaging/m365linux.desktop" "$APPIMG/m365linux.desktop"
install -m 0644 "$ROOT/assets/m365linux-512.png" "$APPIMG/m365linux.png"
APPIMAGE_EXTRACT_AND_RUN=1 ARCH=x86_64 "$TOOLS/appimagetool" -n --runtime-file "$TOOLS/appimage-runtime" \
    "$APPIMG" "$DIST/m365linux-$VERSION-x86_64.AppImage"
tar -czf "$DIST/m365linux-$VERSION-linux-x86_64.tar.gz" -C "$ROOT/build" --transform "s|^m365linux|m365linux-$VERSION|" m365linux
if [ -d "$OVERLAY" ]; then
    echo "==> .deb with the H.264 engine (system FFmpeg + OpenH264)"
    cp -a "$OVERLAY/." "$L/python3.12/site-packages/PySide6/"
    # The packages that provide the codec libraries the engine links, as installed here (e.g. libopenh264-7).
    deps=$(readelf -d "$OVERLAY/Qt/lib/libQt6WebEngineCore.so.6" \
        | sed -n 's/.*NEEDED.*\[\(lib\(avcodec\|avformat\|avutil\|openh264\|opus\|webp\|webpmux\|webpdemux\)\.so\.[0-9]*\)\]/\1/p' \
        | while read -r so; do dpkg -S "/usr/lib/x86_64-linux-gnu/$so" | cut -d: -f1; done | sort -u | paste -sd, - | sed 's/,/, /g')
    [ -n "$deps" ] || { echo "no codec libraries found in the H.264 engine" >&2; exit 1; }
    grep -q 'libdbus-1-3]' "$ROOT/packaging/nfpm.yaml" || { echo "nfpm.yaml deb depends changed: update build.sh" >&2; exit 1; }
    sed "s/libdbus-1-3]/libdbus-1-3, $deps]/" "$ROOT/packaging/nfpm.yaml" > "$ROOT/build/nfpm-h264.yaml"
    (cd "$ROOT" && VERSION="$VERSION" "$TOOLS/nfpm" package -f build/nfpm-h264.yaml -p deb -t "$DIST/$(target deb)")
    echo "    depends on: $deps"
fi
(cd "$DIST" && sha256sum m365linux*"$VERSION"* > "SHA256SUMS-$VERSION")
ls -lh "$DIST"
