# Architecture Decision Records

> **Dependency note:** ADR-0002 … ADR-0014 assume the Qt-based engine of **ADR-0001**, which is *Proposed* until SPIKE-001. If ADR-0001 is rejected, every dependent ADR is reviewed and superseded where needed.

| ADR | Title | Status |
|---|---|---|
| [ADR-0001](ADR-0001-rendering-engine-qt-webengine-pyside6.md) | Rendering engine — Qt WebEngine with PySide6 | Proposed (pending SPIKE-001) |
| [ADR-0002](ADR-0002-ui-technology-qt-widgets.md) | UI technology — Qt Widgets | Accepted |
| [ADR-0003](ADR-0003-functional-core-for-security-decisions.md) | Functional core for security decisions | Accepted |
| [ADR-0004](ADR-0004-language-and-tooling.md) | Language and tooling | Accepted |
| [ADR-0005](ADR-0005-qt-from-pypi-wheels.md) | Qt source — PySide6 wheels from PyPI (+ addendum) | Accepted (conditional on SPIKE-001) |
| [ADR-0006](ADR-0006-service-catalogue-as-python-dataclasses.md) | Service Catalogue as frozen Python data classes | Accepted |
| [ADR-0007](ADR-0007-settings-storage-qsettings.md) | Settings storage — QSettings | Accepted |
| [ADR-0008](ADR-0008-desktop-notifications-dbus.md) | Desktop notifications via freedesktop D-Bus | Accepted |
| [ADR-0009](ADR-0009-suspend-with-lifecycle-discarded.md) | Suspend services with lifecycle state "Discarded" | Accepted (Word/Excel: see ADR-0016) |
| [ADR-0010](ADR-0010-disable-engine-permission-persistence.md) | Disable the engine's own permission persistence | Accepted |
| [ADR-0011](ADR-0011-apparmor-profile-for-sandbox.md) | Ship an AppArmor profile so the engine sandbox can start | Accepted |
| [ADR-0012](ADR-0012-import-linter-layer-rules.md) | Enforce layer rules with import-linter | Accepted |
| [ADR-0013](ADR-0013-ports-and-adapters-structure.md) | Ports & adapters structure (extends ADR-0003) | Accepted |
| [ADR-0014](ADR-0014-stateless-domain-helpers-in-adapters.md) | Adapters may call stateless domain helpers | Accepted |
| [ADR-0015](ADR-0015-pypi-wheels-x11-screen-share.md) | Keep PyPI wheels; screen sharing on X11 only in v1 | Accepted (H.264: see ADR-0017) |
| [ADR-0016](ADR-0016-freeze-word-and-excel.md) | Freeze Word and Excel instead of discarding them; GPU rasterization | Accepted |
| [ADR-0017](ADR-0017-h264-engine-for-teams-screen-sharing.md) | Rebuild Qt WebEngine with H.264 so Teams screen sharing works | Accepted (owner's own builds) |
| [ADR-0018](ADR-0018-download-links-through-a-hidden-sign-in-page.md) | Download links from the right-click menu through a hidden sign-in page | Accepted |
| [ADR-0019](ADR-0019-snap-without-engine-sandbox.md) | The snap runs the engine without its own sandbox; snapd's confinement is the boundary | Accepted |
| [ADR-0020](ADR-0020-snap-downloads-ciscos-openh264.md) | The snap shares screens with Cisco's OpenH264, downloaded when the user turns it on | Accepted |
