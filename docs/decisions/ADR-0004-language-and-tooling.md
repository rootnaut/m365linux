# ADR-0004: Language and tooling

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
NFR-MAINT-03 requires automated tests, linting and type checking on every pull request; NFR-SEC-08 requires pinned dependencies.

## Options considered
### Option A — Python ≥ 3.12 with uv, ruff, mypy, pytest, pytest-qt
- Pros: uv gives fast, locked, reproducible environments; ruff covers lint + format; mypy catches type errors (strict for the domain core); pytest-qt tests Qt code.
- Cons: Several tools to learn.
- Security implications: Lock file supports pinning and scanning.

### Option B — pip + requirements.txt, flake8/black, no type checking
- Pros: Familiar.
- Cons: Weaker reproducibility, no type safety.
- Security implications: Pinning by hand, more drift.

## Decision
Python ≥ 3.12; uv for environments and lock file; ruff; mypy (strict for domain modules); pytest + pytest-qt.

## Rationale
Modern, widely used toolchain with reproducible locking [Known].

## Consequences
- CI runs: ruff, mypy, pytest with coverage, dependency vulnerability scan.

## References
- docs/03-system-architecture.md §10 AD-3
