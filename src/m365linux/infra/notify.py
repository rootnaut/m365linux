"""MOD-NOTIF — desktop notifications (FN-NOTIF-01, 02); NotifyPort (P-09).

Shown through Qt's tray icon, which sends them over the freedesktop D-Bus notification interface
(ADR-0008). PySide6 can't marshal the ``uint32`` id of a hand-made ``Notify`` call [Verified
2026-11-28: "(sisssasa{sv}i) does not match (susssasa{sv}i)"], so Qt's own call is used (D-082).
Plain text only: markup from web content is escaped (ADR-0008). A click opens the service.
"""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Callable

from PySide6.QtWidgets import QSystemTrayIcon

from m365linux.domain.types import ServiceId
from m365linux.domain.url import strip_controls

log = logging.getLogger(__name__)

MAX_TITLE = 120
MAX_BODY = 400


def plain(text: str, limit: int) -> str:
    # Cf too: bidi overrides (U+202E…) let a page spoof what a notification seems to say
    t = "".join(c for c in strip_controls(text or "") if unicodedata.category(c) != "Cf")[:limit]
    return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class TrayNotifier:
    def __init__(self, tray: QSystemTrayIcon, on_click: Callable[[ServiceId], None]) -> None:
        self._tray = tray
        self._on_click = on_click
        self._enabled = True
        self._last: ServiceId | None = None
        self._logged = False
        tray.messageClicked.connect(self._clicked)

    # NotifyPort
    def available(self) -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages()

    def set_enabled(self, on: bool) -> None:
        self._enabled = on

    # called by MOD-WEB's notification presenter
    def show(self, service: ServiceId, title: str, body: str) -> bool:
        if not self._enabled:
            return False
        if not self.available():
            if not self._logged:
                self._logged = True
                log.info("desktop notifications not available")
            return False
        self._last = service
        self._tray.showMessage(plain(title, MAX_TITLE), plain(body, MAX_BODY), QSystemTrayIcon.MessageIcon.NoIcon, 8000)
        return True

    def _clicked(self) -> None:
        if self._last is not None:
            self._on_click(self._last)
