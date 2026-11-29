# ADR-0008: Desktop notifications via freedesktop D-Bus

- **Status:** Accepted (D-049)
- **Date:** 2026-11-04
- **Deciders:** Project owner

## Context
Teams/Outlook notifications must appear as native Linux notifications (FR-F9-01, D-018), clickable to bring the app forward (FR-F9-02).

## Options considered
### Option A — freedesktop Notifications D-Bus interface (via QtDBus)
- Pros: Supported by GNOME, KDE and most desktops; supports actions (click handling).
- Cons: Inside Flatpak, direct D-Bus access needs a permission.
- Security implications: Notification text comes from web content → shown as plain text only.

### Option B — XDG notification portal
- Pros: Designed for sandboxed (Flatpak) apps.
- Cons: Feature support varies between desktops.
- Security implications: Same plain-text rule.

## Decision
Use the freedesktop D-Bus interface; use the portal when running inside Flatpak (final choice with packaging, D-033).

## Rationale
Widest compatibility outside Flatpak; portal is the standard inside it [Known].

## Consequences
- MOD-NOTIF has two small back-ends behind one interface.
- Notification body rendered as plain text (no markup from web content).

## References
- docs/03-system-architecture.md §10 AD-7
