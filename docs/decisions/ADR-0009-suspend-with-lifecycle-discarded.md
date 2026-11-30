# ADR-0009: Suspend services with lifecycle state "Discarded"

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
Word, Excel, PowerPoint, OneDrive and SharePoint are suspended when their time since last shown exceeds the delay (FR-F6-03, D-020); suspended services must release memory (NFR-PERF-03). Teams and Outlook are never suspended (FR-F6-02).

## Options considered
### Option A — Lifecycle state Discarded
- Pros: Entire browsing context discarded → memory released; returning to Active reloads the page.
- Cons: Reload takes a moment; unsaved state could be lost.
- Security implications: Fewer live pages = smaller attack surface.

### Option B — Lifecycle state Frozen
- Pros: Instant return, page stays loaded.
- Cons: Memory is kept → fails NFR-PERF-03.
- Security implications: None specific.

## Decision
Use Discarded for suspendable services.

## Rationale
Meets the memory requirement [Verified: Qt `QWebEnginePage::LifecycleState` — Discarded discards the browsing context, return to Active reloads]. Office on the web autosaves to the cloud [Known].

## Consequences
- SPIKE-001 checks that Office autosave completes before discard and that service workers stop (RS-15).
- Popups of a discarded service close (FR-F7-28).

## References
- docs/03-system-architecture.md §6.4, §10 AD-8
- https://doc-snapshots.qt.io/qtwebengine/qwebenginepage.html
