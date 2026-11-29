# ADR-0002: UI technology — Qt Widgets

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
The app-owned UI is small: main window, sidebar, welcome/offline screens, dialogs (security key, permissions, downloads), settings. It must be keyboard-operable and screen-reader friendly (NFR-USE-03). The project is also a learning vehicle (G-7).

## Options considered
### Option A — Qt Widgets
- Pros: Classic desktop UI written directly in Python; mature accessibility; fewer moving parts; well documented.
- Cons: Less modern look, harder animations.
- Security implications: None specific.

### Option B — QML / Qt Quick
- Pros: Modern declarative UI, animations, touch-friendly.
- Cons: Second language (QML/JS) to learn; more complex Python integration.
- Security implications: More code paths between JS (QML) and Python.

## Decision
Use Qt Widgets for all app-owned UI.

## Rationale
Simpler to learn and maintain, mature accessibility [Known], and the UI is mostly forms and dialogs.

## Consequences
- Visual design stays conventional; styling via Qt style sheets if needed.
- Revisit only if a later version needs a richer UI.

## References
- docs/03-system-architecture.md §10 AD-1
