# ADR-0001: Rendering engine — Qt WebEngine with PySide6

- **Status:** Proposed (pending SPIKE-001)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
The app embeds the Microsoft 365 web apps. Sign-in must happen inside the embedded engine (D-003), so the engine itself must support FIDO2/WebAuthn on Linux (G-3, NFR-COMP-04), Teams calls and screen sharing (FR-F6-08), user-gesture information (FR-F7-02/04, Qt ≥ 6.12) and per-origin permissions (FR-F7-10). Must be open source (D-001, CON-08).

## Options considered
### Option A — Qt WebEngine (Chromium) + PySide6
- Pros: Chromium engine and sandbox; WebAuthn UX API (Qt ≥ 6.7); screen-capture API (Qt ≥ 6.7); per-origin permissions (Qt ≥ 6.8); `isUserInitiated()` (Qt ≥ 6.12); LGPL; Python.
- Cons: Chromium patches lag Chrome (CON-07); Wayland screen sharing depends on build (CON-06).
- Security implications: Chromium sandbox and site isolation; we control navigation and permissions.

### Option B — Electron
- Pros: Chromium close to Chrome's patch level; large ecosystem.
- Cons: No built-in WebAuthn on Linux; workaround intercepts `navigator.credentials` (violates FR-F5-06).
- Security implications: custom WebAuthn shim = risk of origin/RP-ID mistakes.

### Option C — Tauri / WebKitGTK / native GTK
- Pros: low memory.
- Cons: No WebAuthn in WebKitGTK at all.
- Security implications: FIDO2 impossible → fails G-3.

## Decision
Proposed: Qt WebEngine (≥ 6.12) via PySide6. To be accepted only after SPIKE-001 confirms FIDO2 sign-in, Teams calls, screen sharing (X11 + Wayland) and Microsoft 365 compatibility.

## Rationale
Only option with native FIDO2 support on Linux without intercepting WebAuthn [Verified: Qt WebAuthn UX API; WebKit bug 205350; electron#24573]. End-to-end behaviour with Microsoft sign-in [Unverified].

## Consequences
- Follow the Qt release cycle for security updates (NFR-SEC-10).
- If SPIKE-001 fails a must-have, this ADR is rejected and the engine choice reopened.

## References
- docs/decision-log.md D-001, D-002, D-045; docs/03-system-architecture.md
- https://doc.qt.io/qt-6/qml-qtwebengine-webenginewebauthuxrequest.html
- https://doc-snapshots.qt.io/qtwebengine/qwebenginenavigationrequest.html
