# ADR-0017: Rebuild Qt WebEngine with H.264 so Teams screen sharing works

- **Status:** Accepted (2026-12-01); revised 2026-12-11: codecs from the system, built and verified.
  Supersedes the "no H.264" part of ADR-0015.
- **Date:** 2026-12-01
- **Deciders:** Project owner

## Context
Teams screen sharing failed every time on X11. The app side worked: the picker opened, `getDisplayMedia`
returned the screen, the permission was granted. Teams' own log (kept by Teams web in the profile's File
System storage) shows what happened next [Verified 2026-12-01]:

- Teams offered the share to the meeting and the meeting server answered without it:
  `resolveScreenShareRenegotiation … wasSharingOfferred: true, isSharingActive: false,
  remoteRejectedScreenSharing: true`.
- Teams web only offers H.264 or AV1 for video (`allowedVideoCodecs`, `filterCodecsInSdp: true`); AV1 for
  screen sharing needs a server-side flag (`isAv1Allowed`, off by default).
- The PyPI wheel's engine sends VP8, VP9 and AV1 only, no H.264 (ADR-0015, re-checked with
  `RTCRtpSender.getCapabilities`). So the share went out as AV1 and the server refused it.

teams-for-linux does not have this problem because Electron includes H.264.

## Options considered
### Option A: Rebuild the same Qt WebEngine (6.140.0) with proprietary codecs, as an overlay on the wheel
- Pros: Fixes sharing (and outgoing camera video) everywhere Teams needs H.264. Same engine version and
  features as the wheel; the official Qt 6.12.0 SDK is byte-identical to the wheel's Qt, so the result
  drops in. `packaging/build-engine.sh` makes it repeatable; `packaging/build.sh` picks it up.
- Cons: Several hours of compile per engine update, which delays security updates. H.264 is
  patent-encumbered and OpenH264 compiled from source is not covered by Cisco's patent licence.
- Security implications: The engine is no longer the vendor's binary; the owner must rebuild for every
  Qt WebEngine security release (the 14-day promise depends on that rebuild).
### Option B: Open meetings in the system browser for sharing
- Pros: No engine change.
- Cons: Sharing never works in the app.
### Option C: Keep ADR-0015 as is
- Cons: No screen sharing in Teams.

## Decision
Option A, with every codec taken from the system (owner, 2026-12-02: no legal exposure). The rebuilt engine
contains no H.264 code of its own: it links the distribution's FFmpeg (libavcodec60 …) and OpenH264
(libopenh264-7), and `build-engine.sh` refuses to finish if a codec is bundled. On that basis the .deb ships
with it; the other package formats keep the wheel's engine.

## Consequences
- `packaging/build-engine.sh` builds the overlay into `tools/engine/overlay/` (git-ignored);
  `packaging/build.sh` lays it over the wheel when present, and the .deb depends on the codec packages the
  engine links.
- Rebuild the overlay whenever the PySide6 pin changes; the script refuses to run when the Qt SDK is not
  byte-identical to the wheel's Qt, and checks that every engine symbol the rest of the wheel imports is
  present. (Not every symbol the wheel's engine exports: the official 6.140.0 build also exports
  `QtWebEngineCore::initialize`, used only by the WebEngineQuick library the overlay replaces, and libstdc++
  internals.)
- Keep `tools/engine/overlay/` (about 270 MB): every .deb build needs it. The build tree, source and SDK can
  go once a release is verified; a new engine means a new multi-hour build anyway.

## Verification (2026-12-11)
- `RTCRtpSender`/`RTCRtpReceiver.getCapabilities('video')` include `video/H264` (the wheel's engine: neither).
- WebRTC loopback in the packaged engine, sandbox on (renderer in its own user namespace, seccomp active):
  85 frames encoded as H.264 by OpenH264, 85 decoded. The wheel's engine falls back to VP8 in the same test.
- Teams meeting share: confirmed by the owner on the real desktop (2026-12-14).

## References
- ADR-0005, ADR-0015, D-076
