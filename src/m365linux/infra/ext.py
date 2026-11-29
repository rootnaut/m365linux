"""MOD-EXT — hand an approved address to the system browser (FN-EXT-01); BrowserPort (P-08).

Uses Qt's ``QDesktopServices`` (which uses the XDG OpenURI portal inside Flatpak); never ``xdg-open``
directly (D-059 B10, D-080). Only ``http``/``https`` ever leave the app (defence in depth).
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

MAX_LEN = 2048


def handoff_ok(url: str) -> bool:
    if not url or len(url) > MAX_LEN or any(ord(c) < 0x21 or ord(c) == 0x7F for c in url):
        return False
    q = QUrl(url, QUrl.ParsingMode.StrictMode)
    return q.isValid() and q.scheme() in ("http", "https") and bool(q.host())


class DesktopBrowser:
    def __init__(self, opener: Callable[[QUrl], bool] = QDesktopServices.openUrl) -> None:
        self._open = opener

    def open(self, url: str) -> bool:
        if not handoff_ok(url):
            return False
        try:
            return bool(self._open(QUrl(url, QUrl.ParsingMode.StrictMode)))
        except Exception:
            return False
