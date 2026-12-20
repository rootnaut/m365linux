# ADR-0020: The snap shares screens with Cisco's OpenH264, downloaded when the user turns it on

- **Status:** Accepted (2026-12-20)
- **Date:** 2026-12-19
- **Deciders:** Project owner

## Context
Teams shares a screen only in H.264 (ADR-0017). The snap kept the wheel's engine, which has none, so sharing
failed in the snap: Teams logged `CallingScreenSharingMixin: No required video codecs available` and
`startScreenSharingOnCall failed` [Verified 2026-12-19 in snap 1.1.2]. The .deb gets H.264 from the
distribution's packages, but a snap has no such packages: the gnome runtime provides FFmpeg, Opus and WebP,
not OpenH264. The owner's rule stands: the app ships no H.264 code.

## Options considered
### Option A: The H.264 engine in the snap; Cisco's OpenH264 binary downloaded on request (as Firefox does)
- Pros: Sharing works. Cisco licenses its own binary to users at no cost when it is downloaded separately and
  the user controls it. Decoding uses the gnome runtime's FFmpeg, as the .deb uses the system's.
- Cons: One more network destination, opt-in. A new Cisco release needs an app update (the hash is pinned).
### Option B: Bundle OpenH264 in the snap
- Cons: OpenH264 compiled by us is not covered by Cisco's patent licence. Refused.
### Option C: No sharing in the snap
- Cons: The main reason people asked for the snap to work.

## Decision
Option A. The snap ships the H.264 engine. In place of `libopenh264.so.7` it ships a loader
(`packaging/openh264-loader.c`) with no codec inside. It opens Cisco's binary at start, only from the
absolute path in `M365LINUX_OPENH264`.

Settings (snap only) shows Cisco's required text, "OpenH264 Video Codec provided by Cisco Systems, Inc.",
the full licence (`ui/assets/openh264-license.txt`, Cisco's BINARY_LICENSE.txt v1.0) and a Turn on / Turn off
button:
- **Turn on** downloads `https://ciscobinary.openh264.org/libopenh264-2.4.1-linux64.7.so.bz2` (HTTPS, no
  redirects). The app checks the archive's SHA-256, unpacks it, checks the library's SHA-256 and saves it
  atomically as `<data>/openh264/libopenh264.so.7` (0600, under `~/snap/m365linux/`, where AppArmor
  allows it to be mapped). Cisco's published MD5 matches the pinned library.
- **Turn off** deletes the file.

At every start the app checks the file's hash again. If it matches, it sets `M365LINUX_OPENH264`. Otherwise it
starts the engine with `--disable-features=WebRTC-H264WithOpenH264FFmpeg`, so WebRTC offers no H.264 and
Teams never picks a codec that would fail. A change takes effect after a restart.

## Consequences
- The snap build needs `tools/engine/overlay/` (it fails without it) and gcc for the loader.
- Upgrading OpenH264 means a new URL and both hashes in `infra/codec.py`, and an engine linked against the
  same SONAME (`libopenh264.so.7`).
- Network destinations: Microsoft 365, the opt-in update check, and this opt-in download.

## Verification (2026-12-20)
- WebRTC loopback in the H.264 engine with the loader, forcing H.264:
  - with Cisco's binary: frames encoded and decoded as H.264, the same as with the system library;
  - with no binary, or a relative path: no frames and no crash;
  - with the feature off: H.264 is not offered (VP8, AV1, VP9 only).

## References
- ADR-0017, ADR-0019; https://www.openh264.org/BINARY_LICENSE.txt; https://www.openh264.org/faq.html
