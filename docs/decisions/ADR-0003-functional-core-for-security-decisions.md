# ADR-0003: Functional core for security decisions

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
All navigation, link and permission decisions (F7) are security-critical, must reach 90 % test coverage (NFR-MAINT-04) and must be reviewable (PROC-01).

## Options considered
### Option A — Pure-Python functional core ("functional core, imperative shell")
- Pros: Decisions are pure functions over plain data → fast, exhaustive unit tests without Qt, browser or Microsoft account; easy to review.
- Cons: Needs an adapter layer that translates engine events and executes decisions.
- Security implications: The gatekeeper is small, isolated and testable against attack scenarios (MUC-01…09).

### Option B — Logic inside Qt page subclasses
- Pros: Less code at first.
- Cons: Tests need a running engine; logic mixed with side effects; harder review.
- Security implications: Higher risk of untested edge cases.

## Decision
Security decisions live in domain modules (MOD-CAT, MOD-NAV, MOD-PERM, MOD-URL, MOD-MSG) that import nothing from Qt or other layers. MOD-WEB translates and executes.

## Rationale
Separating decision from execution is the standard way to make critical logic testable [Known].

## Consequences
- Import rules enforced by tooling (e.g. an import-linter check in CI).
- Engine events must be fully described as plain data (e.g. `NavigationEvent`).

## References
- docs/03-system-architecture.md §2.2, AD-2
