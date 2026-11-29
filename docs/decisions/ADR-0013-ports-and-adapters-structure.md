# ADR-0013: Ports & adapters structure (extends ADR-0003)

- **Status:** Accepted (D-056)
- **Date:** 2026-11-04
- **Deciders:** Project owner
- **Extends:** ADR-0003 (remains valid)

## Context
ADR-0003 put security decisions into a pure-Python core with five modules, with MOD-WEB translating and executing. Reviews REV-003/REV-004 showed that this alone left dependency cycles (engine ↔ UI), shell-held security state, unclear ownership of web views, and a fail-open risk if the decision path is asynchronous (Qt accepts unhandled navigations by default [Verified]).

## Options considered
### Option A — Ports & adapters ("hexagonal") around the functional core
- Pros: Application layer defines interfaces (ports); UI and infrastructure implement them; no cycles; composition root wires everything; enforceable by import-linter (ADR-0012).
- Cons: More interfaces and wiring code.
- Security implications: Clear, testable path from engine event to decision; synchronous decision rule can be stated per port.

### Option B — Keep ADR-0003 structure, fix cycles case by case
- Pros: Less upfront structure.
- Cons: Cycles and ownership questions return with every feature.
- Security implications: Higher risk of fail-open wiring.

## Decision
Adopt ports & adapters around the ADR-0003 core:
- Layers: composition root (MOD-MAIN) → bootstrap (MOD-BOOT, stdlib only) · presentation / infrastructure adapters → application (coordinators + ports) → domain core.
- The domain core grows to ten modules (catalogue, URL, navigation, permissions, sign-in state, workspace state, organisation hosts, download policy, audit events, messages); **each fact has exactly one owner**.
- **Navigation and new-window decisions are synchronous**: the engine adapter calls the decision port directly inside its handler and performs exactly one accept/reject; only audit writes may be deferred.
- The engine adapter owns pages; presentation owns views and windows; the composition root connects them.

## Rationale
Removes cycles, keeps security state in testable code, and makes fail-closed wiring explicit [Known].

## Consequences
- Module and function catalogues (07/08) follow the port → adapter table in 03 §4.
- import-linter contracts mirror the layer list.

## References
- ADR-0003, ADR-0012; REV-003 AR-1…AR-3; REV-004 N1, AN-2…AN-7; docs/03-system-architecture.md v3
