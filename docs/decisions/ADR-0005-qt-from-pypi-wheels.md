# ADR-0005: Qt source — PySide6 wheels from PyPI

- **Status:** Accepted (D-049), conditional on SPIKE-001
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
We need Qt WebEngine ≥ 6.12 (NFR-COMP-02) and must ship a release within 14 days of an engine security release (NFR-SEC-10, D-043). Wayland screen sharing needs a WebEngine build with PipeWire (CON-06).

## Options considered
### Option A — PySide6 wheels from PyPI, bundled with the app
- Pros: Same Qt version on every distribution; we control when to update (14-day promise feasible).
- Cons: Larger download; PipeWire support inside the wheel's WebEngine [Unverified].
- Security implications: We are responsible for shipping engine updates promptly.

### Option B — Distribution Qt/PySide6 packages
- Pros: Smaller; updated by the distribution.
- Cons: Versions differ per distribution (often below 6.12); PipeWire build varies; 14-day promise not in our hands.
- Security implications: Patch timing depends on each distribution.

## Decision
Use PySide6 wheels from PyPI, version-pinned, bundled with the app — provided SPIKE-001 confirms screen sharing works with them on Wayland.

## Rationale
Only option that guarantees the minimum Qt version and our patch timing [Known].

## Consequences
- Packaging (D-033) must bundle the wheels.
- If the wheel lacks PipeWire support, revisit (new ADR).

## Addendum — 2026-11-04 (D-051 B9, REV-003 AS-12/AR-14)
Decision unchanged; additional consequences approved by the owner:
- Bundling makes this project the **patch owner** for Chromium and its bundled libraries; distribution updates no longer cover them.
- Install only from a **hash-locked** lock file (uv).
- Monitor Qt WebEngine security notices; always track the **newest Qt minor** release (open-source patch releases end when the next minor ships).
- Document the real lag behind Chrome under CON-07.
- SPIKE-001 checks codec support (wheels lack proprietary codecs) and records third-party licences for the licence inventory (NFR-LEGAL-02).

## References
- docs/03-system-architecture.md §8, §10 AD-4
