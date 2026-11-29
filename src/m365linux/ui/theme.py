"""M365Linux look (D-086): Fluent-style, flat, light/dark from the system, accent from the logo.

Design rules (UI UX Pro Max guidance, adapted): semantic colour tokens only (no raw hex in widgets),
text contrast ≥ 4.5:1 (tested), visible focus, 150–200 ms transitions, reduced motion respected,
system font only (no web fonts: NFR-PRIV-02).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from importlib import resources

from PySide6 import QtDBus
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

log = logging.getLogger(__name__)

ANIM_MS = 180


@dataclass(frozen=True)
class Tokens:
    dark: bool
    window: str  # app background
    surface: str  # bars, cards, dialogs
    border: str
    text: str
    muted: str  # secondary text
    accent: str  # brand / primary action
    on_accent: str
    accent_text: str  # accent used as text/underline on surface
    hover: str
    selected: str
    focus: str
    warning_bg: str
    warning_text: str
    disabled: str
    logo_plate: str  # behind the logo so the black penguin stays visible on dark backgrounds
    # Top bar in the Teams style (owner request: purple bar, D-096)
    bar: str = "#464775"
    bar_text: str = "#FFFFFF"
    bar_muted: str = "#D6D7EE"
    bar_hover: str = "#53558A"
    bar_selected: str = "#5B5D9C"
    bar_disabled: str = "#A9AAD0"
    bar_plate: str = "#E9EAF6"


LIGHT = Tokens(
    dark=False, window="#F5F5F5", surface="#FFFFFF", border="#E1DFDD", text="#252423", muted="#616161",
    accent="#6264A7", on_accent="#FFFFFF", accent_text="#4F52B2", hover="#F0F0F0", selected="#E8EBFA",
    focus="#4F52B2", warning_bg="#FFF4CE", warning_text="#4A3A00", disabled="#8E8E99",
    logo_plate="transparent",
)  # fmt: skip
DARK = Tokens(
    dark=True, window="#1F1F1F", surface="#292929", border="#3B3A39", text="#FFFFFF", muted="#ADADAD",
    accent="#7F85F5", on_accent="#1F1F1F", accent_text="#B4B6F4", hover="#3B3A39", selected="#33344A",
    focus="#B4B6F4", warning_bg="#433519", warning_text="#FFE7A3", disabled="#7A7A86",
    logo_plate="#E9EAF6",
)  # fmt: skip


def _portal_read(namespace: str, key: str) -> object | None:
    """org.freedesktop.portal.Settings.ReadOne; None when unavailable (fail to defaults)."""
    try:
        bus = QtDBus.QDBusConnection.sessionBus()
        if not bus.isConnected():
            return None
        iface = QtDBus.QDBusInterface("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                                      "org.freedesktop.portal.Settings", bus)  # fmt: skip
        iface.setTimeout(150)  # read on the GUI thread before the window shows
        r = iface.call("ReadOne", namespace, key)
        if r.type() is not QtDBus.QDBusMessage.MessageType.ReplyMessage:
            return None  # error reply, e.g. "Requested setting not found"
        args = r.arguments()
        if not args:
            return None
        v = args[0]
        return v.variant() if hasattr(v, "variant") else v
    except Exception:
        return None


def system_is_dark() -> bool:
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme is Qt.ColorScheme.Dark:
        return True
    if scheme is Qt.ColorScheme.Light:
        return False
    return _portal_read("org.freedesktop.appearance", "color-scheme") == 1  # 1 = prefer dark


def animations_enabled() -> bool:
    v = _portal_read("org.gnome.desktop.interface", "enable-animations")
    return v is not False


def tokens(dark: bool | None = None) -> Tokens:
    return DARK if (system_is_dark() if dark is None else dark) else LIGHT


def _asset(name: str) -> str:
    return str(resources.files("m365linux.ui").joinpath(f"assets/{name}"))


def stylesheet(t: Tokens) -> str:
    check_url = _asset("check.svg")
    return f"""
QMainWindow, QDialog {{ background: {t.window}; color: {t.text}; }}
QWidget {{ color: {t.text}; }}
QLabel[role="muted"] {{ color: {t.muted}; }}
QLabel[role="title"] {{ font-size: 22pt; font-weight: 700; }}
QLabel[role="brand"] {{ font-size: 12pt; font-weight: 700; }}
#TopBar {{ background: {t.bar}; }}
#TopBar QLabel {{ color: {t.bar_text}; }}
#RevealStrip {{ background: {t.bar}; }}
#RevealStrip:hover {{ background: {t.bar_selected}; }}
QToolButton#Tab {{
    border: none; border-radius: 6px; padding: 6px 12px; margin: 6px 2px;
    color: {t.bar_muted}; background: transparent; font-weight: 600;
}}
QToolButton#Tab:hover {{ background: {t.bar_hover}; color: {t.bar_text}; }}
QToolButton#Tab:checked {{
    background: {t.bar_selected}; color: {t.bar_text};
    border-bottom: 2px solid {t.bar_text}; border-bottom-left-radius: 0; border-bottom-right-radius: 0;
}}
QToolButton#Tab:disabled {{ color: {t.bar_disabled}; }}
QToolButton#Tab:focus, QToolButton#IconButton:focus {{ outline: none; border: 2px solid {t.bar_text}; }}
QPushButton:focus {{ outline: none; border: 2px solid {t.focus}; }}
QToolButton#IconButton {{ border: none; border-radius: 6px; padding: 6px; margin: 6px 2px; background: transparent; }}
QToolButton#IconButton:hover {{ background: {t.bar_hover}; }}
QPushButton {{
    background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
    border-radius: 6px; padding: 7px 16px; min-height: 22px;
}}
QPushButton:hover {{ background: {t.hover}; }}
QPushButton[role="primary"] {{
    background: {t.accent}; color: {t.on_accent}; border: 1px solid {t.accent}; font-weight: 600;
}}
QPushButton[role="primary"]:hover {{ background: {t.accent_text}; }}
#MessageBar {{ background: {t.warning_bg}; border-bottom: 1px solid {t.border}; }}
#MessageBar QLabel {{ color: {t.warning_text}; }}
#Card {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 12px; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px; height: 16px; border: 1px solid {t.muted}; background: {t.surface};
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; image: url("{check_url}"); }}
QRadioButton::indicator:checked {{
    background: {t.accent}; border: 4px solid {t.surface}; border-radius: 12px; outline: none;
}}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {t.focus}; }}
QListView, QPlainTextEdit, QLineEdit {{
    background: {t.surface}; border: 1px solid {t.border}; border-radius: 6px; padding: 4px;
}}
QTabWidget::pane {{ border: 1px solid {t.border}; border-radius: 6px; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; }}
"""


def palette(t: Tokens) -> QPalette:
    """Native widgets (spin boxes, file dialogs, menus) follow the theme too."""
    p = QPalette()
    R = QPalette.ColorRole
    for role, color in (
        (R.Window, t.window), (R.WindowText, t.text), (R.Base, t.surface), (R.AlternateBase, t.hover),
        (R.Text, t.text), (R.Button, t.surface), (R.ButtonText, t.text), (R.Highlight, t.accent),
        (R.HighlightedText, t.on_accent), (R.ToolTipBase, t.surface), (R.ToolTipText, t.text),
        (R.PlaceholderText, t.muted), (R.Link, t.accent_text), (R.Mid, t.border), (R.Light, t.surface),
    ):  # fmt: skip
        p.setColor(role, QColor(color))
    for role in (R.WindowText, R.Text, R.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(t.disabled))
    return p


# ---------------------------------------------------------------- WCAG contrast (used by tests)
def _lum(hex_color: str) -> float:
    rgb = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)
