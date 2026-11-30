# ADR-0012: Enforce layer rules with import-linter

- **Status:** Accepted (D-053)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
ADR-0003 requires the domain core to import nothing from Qt or other layers, and REV-003 (AR-1) requires dependencies to point inwards without cycles. Rules that are only written down drift over time.

## Options considered
### Option A — import-linter in CI (development only)
- Pros: Automatic check of layer and independence contracts on every pull request.
- Cons: One more development tool.
- Security implications: Keeps the security core free of side effects; not shipped to users.

### Option B — Code review only
- Pros: No tool.
- Cons: Easy to miss.
- Security implications: Higher risk of the core gaining hidden dependencies.

## Decision
Add import-linter as a development dependency; CI fails on any layer or cycle violation.

## Rationale
Cheap, automated enforcement of the architecture [Known].

## Consequences
- The module dependency graph in 03 §4 is the source for the contracts.

## References
- ADR-0003; REV-003 AR-1, AR-15
