# ADR-0014: Adapters may call stateless domain helpers

- **Status:** Accepted (D-060)
- **Date:** 2026-11-04
- **Deciders:** Project owner
- **Refines:** ADR-0013 (layer rule 3 in 03 §4.5)

## Context
03 §4.5 rule 3 allowed adapters (L2) to import only application ports and domain *types*. In practice several adapters need small, pure domain functions: message formatting (MOD-MSG), address cleaning before hand-off (MOD-URL), audit record escaping (MOD-AUDEV), validation of stored values (MOD-PERM/MOD-TENANT validators). REV-005 (CA-6) flagged the mismatch.

## Options considered
### Option A — Allow stateless domain helpers in adapters
- Pros: Simple; no pass-through code in the application layer; helpers are pure and already tested.
- Cons: Slightly wider import surface for adapters.
- Security implications: None as long as only stateless helpers are allowed — security *decisions* with state stay behind L3.

### Option B — Route everything through L3
- Pros: Strictest layering.
- Cons: Many thin pass-through functions; more code without security benefit.
- Security implications: Same.

## Decision
Adapters may import **stateless** domain helper functions (formatting, cleaning, validation, record escaping). Functions that own or change state (navigation decisions, permission decisions, workspace and sign-in state) are reached only through L3.

## Rationale
Keeps the layering meaningful while avoiding pointless indirection [Known].

## Consequences
- import-linter contracts list the allowed helper modules/functions explicitly.
- Each helper is marked "stateless helper" in 08.

## References
- ADR-0012, ADR-0013; REV-005 CA-6; docs/03-system-architecture.md §4.5
