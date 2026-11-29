# ADR-0015: Keep PyPI wheels; screen sharing on X11 only in v1

- **Status:** Accepted (D-076) — refines the SPIKE-001 condition of ADR-0005
- **Date:** 2026-11-07
- **Deciders:** Project owner

## Context
ADR-0005 accepted PySide6 wheels from PyPI on condition that SPIKE-001 confirms Wayland screen sharing. SPIKE-001 round 1 [Verified]: the `pyside6-webengine 6.12.0.140` wheel contains **no PipeWire / ScreenCast portal support** and **no H.264** (WebRTC video: VP8, VP9, AV1). Debian/Kali ship Qt WebEngine 6.10 (below the 6.12 minimum).

## Options considered
### Option A — Keep PyPI wheels; screen sharing on X11 only; Wayland shows "not supported"
- Pros: Keeps Qt ≥ 6.12 everywhere and the 14-day patch promise; matches D-011 (X11 recommended).
- Cons: Wayland users cannot share their screen in v1; H.264-only media will not play.
- Security implications: Unchanged (we stay patch owner).
### Option B — Build Qt WebEngine ourselves with PipeWire (+ optionally proprietary codecs)
- Pros: Full Wayland support.
- Cons: Very large build effort per release; H.264 brings patent/licence obligations; breaks the 14-day promise for a one-person project.
- Security implications: Self-built engine increases patch latency.
### Option C — Distribution packages
- Pros: Possibly PipeWire-enabled.
- Cons: Below 6.12 on current Debian/Kali; patch timing not ours.

## Decision
Option A. MOD-PLAT reports screen sharing as unsupported on Wayland when the engine lacks PipeWire (detected, not assumed). Revisit when an official wheel or distribution build ≥ 6.12 with PipeWire is available.

## Consequences
- Setup guide states: screen sharing needs an X11 session in v1.
- Teams video calls must work with VP8/VP9 — confirmed in SPIKE-001 round 2 (E4); if not, this ADR is superseded.
- R-009 tracks the limitation.

## References
- ADR-0005, D-011, D-076, docs/spikes/SPIKE-001-results.md
