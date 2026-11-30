# ADR-0007: Settings storage — QSettings

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
Settings, remembered permissions and organisation hosts are stored locally, without secrets (FR-F10-04), files 0600 (NFR-SEC-07). Fewer dependencies reduce supply-chain risk (NFR-SEC-08).

## Options considered
### Option A — QSettings (INI format, built into Qt)
- Pros: No extra dependency; XDG-compliant location; simple API.
- Cons: Weakly typed values (wrap in a typed layer).
- Security implications: Smaller supply chain.

### Option B — TOML with an extra library
- Pros: Human-friendly, typed.
- Cons: Extra dependency (writing TOML is not in Python's standard library).
- Security implications: One more package to pin and scan.

## Decision
Use QSettings behind a small typed wrapper in MOD-CFG.

## Rationale
No new dependency; adequate for a small set of settings [Known].

## Consequences
- MOD-CFG sets file permissions explicitly (0600) and validates values on load.

## References
- docs/03-system-architecture.md §10 AD-6
