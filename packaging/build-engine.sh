#!/usr/bin/env bash
# Builds Qt WebEngine with H.264 (proprietary codecs + OpenH264 for WebRTC) for the pinned PySide6, into
# tools/engine/overlay/PySide6/. packaging/build.sh lays that overlay over the wheel's engine when it exists.
#
# Why (ADR-0017): Teams' meeting server rejects a screen share it cannot receive as H.264, and the PyPI wheel's
# engine has no H.264 (VP8/VP9/AV1 only) [Verified 2026-12-01: remoteRejectedScreenSharing in Teams' own log].
# Licence: the engine gets no H.264 codec of its own. It links the distribution's FFmpeg (decoding) and OpenH264
# (encoding), as Debian's own Qt WebEngine does for OpenH264, so the H.264 code comes from the distribution's archive,
# not from this project. The build refuses to finish if either codec would be bundled.
#
# Needs the Debian/Ubuntu packages in DEPS (checked below). About 60 GB of disk and several hours on 8 cores.
# Re-run after every PySide6 / Qt WebEngine update, on the distribution release you package for (the codec
# libraries' versions are part of the result: Ubuntu 24.04 = libavcodec60 + libopenh264-7).
set -euo pipefail

# Without these, configure only warns and switches the engine build off (nss, flex, bison, gperf) or X11 off.
DEPS="gperf bison flex libnss3-dev libnspr4-dev libgbm-dev libdrm-dev libx11-xcb-dev libxcb-dri3-dev
  libxkbcommon-x11-dev libxkbfile-dev libxshmfence-dev libasound2-dev libpulse-dev libudev-dev libpci-dev
  mesa-common-dev libgl1-mesa-dev libavcodec-dev libavformat-dev libavutil-dev libopenh264-dev libopus-dev libwebp-dev"
missing=$(for p in $DEPS; do dpkg -s "$p" >/dev/null 2>&1 || echo "$p"; done)
[ -z "$missing" ] || { echo "first run: sudo apt install" $missing >&2; exit 1; }

ROOT=$(cd "$(dirname "$0")/.." && pwd)
T="$ROOT/tools/engine"   # git-ignored, like the rest of tools/

QT_VERSION=6.12.0     # = the PySide6 pin in requirements.txt
QWE_VERSION=6.140.0   # = qWebEngineVersion() of that wheel (Qt WebEngine is versioned on its own since 6.140)
QWE_URL="https://download.qt.io/official_releases/qtwebengine/6.140/$QWE_VERSION/src/qtwebengine-everywhere-src-$QWE_VERSION.tar.xz"
QWE_SHA=82352854a1d01dfe6abeefaf023554e4722c1d7df48ba3ce0078f6c0a9c7e1a3
NODE_VERSION=22.23.5  # the build needs Node.js >= 20; Ubuntu 24.04 has 18
NODE_URL="https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz"
NODE_SHA=cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8

fetch() {  # url sha256 file: download once; a file whose hash does not match is deleted, never used
    if [ ! -f "$3" ]; then curl -fsSL --retry 3 -o "$3.part" "$1" && mv "$3.part" "$3"; fi
    echo "$2  $3" | sha256sum -c --quiet - || { rm -f "$3"; echo "checksum mismatch: $3" >&2; exit 1; }
}

# The untouched wheel (the project's dev venv, from requirements.txt) is the reference for every check below.
WHEEL_QT=$(ls -d "$ROOT"/.venv/lib/python3*/site-packages/PySide6/Qt 2>/dev/null | head -1 || true)
[ -n "$WHEEL_QT" ] || { echo "no .venv with PySide6: create it from requirements.txt first" >&2; exit 1; }

mkdir -p "$T"
SRC_TAR="$T/qtwebengine-everywhere-src-$QWE_VERSION.tar.xz"
fetch "$QWE_URL" "$QWE_SHA" "$SRC_TAR"
fetch "$NODE_URL" "$NODE_SHA" "$T/node-v$NODE_VERSION-linux-x64.tar.xz"

echo "==> tools"
[ -x "$T/venv/bin/python" ] || python3 -m venv "$T/venv"
"$T/venv/bin/pip" install -q --disable-pip-version-check \
    aqtinstall==3.3.0 cmake==4.5.1 ninja==1.13.2 html5lib==1.1 patchelf==0.19.3.0
SDK="$T/qt/$QT_VERSION/gcc_64"
[ -d "$SDK" ] || "$T/venv/bin/aqt" install-qt linux desktop "$QT_VERSION" linux_gcc_64 \
    -m qtwebchannel qtpositioning --outputdir "$T/qt"
# A drop-in engine must be built against exactly the Qt the wheel ships [Verified: byte-identical for 6.12.0].
cmp -s "$SDK/lib/libQt6Core.so.6" "$WHEEL_QT/lib/libQt6Core.so.6" \
    || { echo "the Qt SDK is not the wheel's Qt: check QT_VERSION against requirements.txt" >&2; exit 1; }
NODE_DIR="$T/node-v$NODE_VERSION-linux-x64"
[ -x "$NODE_DIR/bin/node" ] || tar -xJf "$T/node-v$NODE_VERSION-linux-x64.tar.xz" -C "$T"
SRC="$T/qtwebengine-everywhere-src-$QWE_VERSION"
[ -d "$SRC" ] || tar -xJf "$SRC_TAR" -C "$T"
# The distribution's FFmpeg lacks a function only Chromium's FFmpeg copy has; the patch says why it is safe.
grep -q av_stream_get_first_dts "$SRC/src/3rdparty/chromium/media/filters/ffmpeg_demuxer.cc" \
    && patch -d "$SRC" -p1 --forward --batch < "$ROOT/packaging/engine-patches/ffmpeg-demuxer-without-first-dts.patch"

export PATH="$NODE_DIR/bin:$T/venv/bin:$PATH"
export PYTHON3_PATH="$T/venv"   # configure.cmake: the Python with html5lib
ulimit -n "$(ulimit -Hn)" 2>/dev/null || true  # Chromium's link opens thousands of files

echo "==> configure (H.264 on through the system codecs; every other choice as in the official build)"
B="$T/build"
# Codecs come from the system (licence, see top), with the Opus and WebP that the system FFmpeg links (Qt requires
# them to match). TEST_libavformat only probes the function the patch above removes. Everything else stays bundled.
# A fresh cache every time: on a reconfigure Qt skips or auto-resets features it caches, so the flags below would
# not be what gets built [Verified 2026-12-02]. Compiled files stay; only the configure step reruns.
rm -f "$B/CMakeCache.txt"
cmake -S "$SRC" -B "$B" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_PREFIX_PATH="$SDK" \
    -DQT_BUILD_TESTS=OFF -DQT_BUILD_EXAMPLES=OFF -DQT_GENERATE_SBOM=OFF \
    -DFEATURE_webengine_proprietary_codecs=ON \
    -DFEATURE_webengine_jumbo_build=ON \
    -DFEATURE_webenginedriver=OFF -DFEATURE_qtpdf_build=OFF \
    -DFEATURE_webengine_webrtc_pipewire=OFF \
    -DFEATURE_webengine_system_openh264=ON -DFEATURE_webengine_system_ffmpeg=ON -DTEST_libavformat=ON \
    -DFEATURE_webengine_system_libwebp=ON -DFEATURE_webengine_system_libopenjpeg2=OFF \
    -DFEATURE_webengine_system_opus=ON -DFEATURE_webengine_system_snappy=OFF \
    -DFEATURE_webengine_system_glib=OFF -DFEATURE_webengine_system_minizip=OFF \
    -DFEATURE_webengine_system_libxml=OFF -DFEATURE_webengine_system_lcms2=OFF \
    -DFEATURE_webengine_system_libtiff=OFF
for f in proprietary_codecs system_ffmpeg system_openh264; do  # a missing -dev package silently means "bundled"
    grep -q "QT_FEATURE_webengine_$f:INTERNAL=ON" "$B/CMakeCache.txt" || { echo "webengine_$f did not get enabled" >&2; exit 1; }
done

echo "==> build (hours)"
cmake --build "$B" --parallel "$(nproc)"
rm -rf "$T/stage" && DESTDIR="$T/stage" cmake --install "$B" >/dev/null
S="$T/stage$SDK"

echo "==> overlay"
O="$T/overlay/PySide6/Qt"
rm -rf "$T/overlay" && mkdir -p "$O/lib" "$O/libexec" "$O/resources" "$O/translations/qtwebengine_locales"
for m in WebEngineCore WebEngineWidgets WebEngineQuick WebEngineQuickDelegatesQml; do
    cp -L "$S/lib/libQt6$m.so.6" "$O/lib/"
done
cp "$S/libexec/QtWebEngineProcess" "$O/libexec/"
cp "$S/resources/"* "$O/resources/"   # paks and the V8 snapshot must come from the same build as the library
cp "$S/translations/qtwebengine_locales/"*.pak "$O/translations/qtwebengine_locales/"
strip --strip-unneeded "$O/lib/"*.so.6 "$O/libexec/QtWebEngineProcess"
patchelf --set-rpath '$ORIGIN' "$O/lib/"*.so.6                      # as in the wheel
patchelf --set-rpath '$ORIGIN/:$ORIGIN/../lib' "$O/libexec/QtWebEngineProcess"

# What stays from the wheel (Python bindings, other Qt libraries, plugins) may import nothing from the engine that
# the rebuild lacks. Not "everything the wheel's engine exports": that also lists symbols only the replaced
# libraries use and libstdc++ template internals (6.140.0: QtWebEngineCore::initialize, __to_chars_10_impl).
defs() { nm -D --defined-only "$@" | awk 'NF == 3 {print $3}' | sed 's/@.*//' | sort -u; }
engine="libQt6WebEngine(Core|Widgets|Quick|QuickDelegatesQml)\.so\.6$|/QtWebEngineProcess$"
kept=$(find "$WHEEL_QT/.." -type f \( -name '*.so' -o -name '*.so.*' \) | grep -v -E "$engine")
imports=$(for f in $kept; do nm -D --undefined-only "$f" 2>/dev/null | awk '{print $2}'; done | sed 's/@.*//' | sort -u)
wheel_engine=$(defs "$WHEEL_QT"/lib/libQt6WebEngine{Core,Widgets,Quick,QuickDelegatesQml}.so.6)
needed=$(comm -12 <(echo "$imports") <(echo "$wheel_engine"))
missing=$(comm -23 <(echo "$needed") <(defs "$O"/lib/*.so.6))
[ -z "$missing" ] || {
    echo "ABI check: the rebuilt engine lacks $(echo "$missing" | wc -l) symbols the wheel imports, e.g.:" >&2
    echo "$missing" | head -5 >&2
    exit 1
}
echo "ABI check: all $(echo "$needed" | wc -l) engine symbols the wheel imports are present"
for l in libavcodec libavformat libavutil libopenh264; do  # the licence rests on these coming from the system
    readelf -d "$O/lib/libQt6WebEngineCore.so.6" | grep -q "NEEDED.*\[$l\.so\." \
        || { echo "codec check: the engine does not use the system $l" >&2; exit 1; }
done
echo "codec check: H.264 comes from the system FFmpeg and OpenH264"
echo "done: $T/overlay (packaging/build.sh uses it automatically)"
