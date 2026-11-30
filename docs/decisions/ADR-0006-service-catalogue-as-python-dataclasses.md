# ADR-0006: Service Catalogue as frozen Python data classes

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
The catalogue is the security policy (D-007): fixed, not modifiable at runtime (FR-F2-04), the only place for Microsoft addresses (NFR-MAINT-05), changes need review (PROC-04).

## Options considered
### Option A — Frozen Python data classes in the code
- Pros: Type-checked by mypy; reviewed like code; immutable at runtime; part of the signed release.
- Cons: Changing an address requires a release.
- Security implications: No file to tamper with at runtime.

### Option B — TOML/JSON data file shipped read-only
- Pros: Easier to read for non-programmers.
- Cons: Needs schema validation; a file that could be swapped if packaging is weak.
- Security implications: Extra validation and integrity concerns.

## Decision
Define the catalogue as frozen Python data classes inside MOD-CAT.

## Rationale
Strongest guarantees with the least machinery [Known].

## Consequences
- Every catalogue change is a reviewed pull request with an ADR when it touches the suffix list (PROC-04).

## References
- docs/03-system-architecture.md §10 AD-5
