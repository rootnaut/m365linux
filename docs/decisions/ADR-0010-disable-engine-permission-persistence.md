# ADR-0010: Disable the engine's own permission persistence

- **Status:** Accepted (D-051 B2)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
Since Qt 6.8, `QWebEngineProfile` stores permission answers itself; the default policy is *StoreOnDisk* [Verified: Qt docs]. Remembered answers may then never reach our `permissionRequested` handler, bypassing "ask every time" for screen sharing (FR-F7-11b), revocation in Settings (FR-F7-16), the wipe (FR-F4-04) and MOD-PERM as the single decision point (FR-F7-10). Found in REV-003 (AS-3).

## Options considered
### Option A — Policy *AskEveryTime*; our store (MOD-CFG) is the only one
- Pros: Every request reaches our policy; revocation and wipe are fully under our control.
- Cons: Qt describes this mode as kept for backwards compatibility / not recommended.
- Security implications: Single source of truth for permissions.

### Option B — Keep *StoreOnDisk* and mirror it
- Pros: Uses Qt's default.
- Cons: Two stores that can disagree; "ask every time" not guaranteed.
- Security implications: Policy can be bypassed by stale engine state.

### Option C — *StoreInMemory*
- Pros: Nothing on disk.
- Cons: Still a second store during a session; revocation timing unclear.
- Security implications: Partial bypass within a session.

## Decision
Set the profile's persistent-permissions policy to *AskEveryTime*; remembered answers live only in MOD-CFG and are applied by MOD-PERM.

## Rationale
Guarantees every request passes our policy [Verified: policy enum in Qt docs]. The "not recommended" note concerns convenience, not security.

## Consequences
- Test: a revoked permission prompts again; screen sharing always prompts.
- Re-check this option on every Qt upgrade (it could be removed in future Qt versions).

## References
- REV-003 AS-3; FR-F7-10, FR-F7-11b, FR-F7-16, FR-PLAT-09
- https://doc-snapshots.qt.io/qtwebengine/qwebengineprofile.html
