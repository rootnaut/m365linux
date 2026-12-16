# ADR-0011: Ship an AppArmor profile so the engine sandbox can start

- **Status:** Accepted (D-053)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
The app refuses to run without the engine sandbox (FR-PLAT-07). With bundled PySide6 wheels (ADR-0005) the sandbox needs unprivileged user namespaces; Ubuntu ≥ 23.10 restricts them via AppArmor unless the application has an AppArmor profile [Verified: Qt WebEngine platform notes]. Without a profile the app would not start on Ubuntu. Found in REV-003 (AS-5).

## Options considered
### Option A — Ship an AppArmor profile with the native package
- Pros: Sandbox works on Ubuntu; fail-closed rule stays intact.
- Cons: Packaging work; profile must be installed with root rights by the package.
- Security implications: Keeps the renderer sandbox on.

### Option B — Ask users to change system settings
- Pros: No packaging work.
- Cons: Weakens the system for all apps; confusing.
- Security implications: Worse system-wide.

### Option C — Allow running without sandbox on such systems
- Pros: Works everywhere.
- Cons: Violates FR-PLAT-07 / NFR-SEC-04.
- Security implications: Unacceptable.

## Decision
Native packages ship an AppArmor profile for the app's engine processes. Flatpak behaviour is checked in SPIKE-001 and decided with packaging (D-033). The snap is the one exception to Option C's verdict: see ADR-0019.

## Rationale
Only option that keeps the sandbox on without weakening the system [Known].

## Consequences
- "check my system" reports when the profile is missing.
- Setup guide explains the profile for manual installs.

## References
- REV-003 AS-5; FR-PLAT-07; NFR-SEC-04; ADR-0005
