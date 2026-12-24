"""MOD-NOTIF — desktop notifications (FN-NOTIF-01, 02); NotifyPort (P-09).

The owner's rule (2026-12-11): only Teams meetings and calls, and Outlook's meeting reminders (2026-12-14), pop up on
the desktop, and stay until clicked; everything else (chats, mail) plays a sound only. Every notification also
wiggles the dock; while the window is closed, the tray icon shows mail and Teams' unread number (2026-12-24).
Pop-ups are sent over the freedesktop D-Bus notification interface (ADR-0008) through GIO (``gio_sender``): PySide6
can't marshal the ``uint32`` id of a hand-made ``Notify`` call [Verified 2026-11-28: "(sisssasa{sv}i) does
not match (susssasa{sv}i)"] (D-082), and Qt's tray message is "low" urgency, which GNOME never pops up.
Qt's tray message stays the fallback. Plain text only: markup from web content is escaped (ADR-0008).
A click raises the app (GNOME); with Qt's tray message, the server may report it and the service opens.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import unicodedata
from collections.abc import Callable

from PySide6.QtDBus import QDBusConnection, QDBusMessage
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import QSystemTrayIcon

from m365linux.domain import catalogue as cat
from m365linux.domain.types import ServiceId
from m365linux.domain.url import strip_controls

log = logging.getLogger(__name__)
trace = logging.getLogger("m365linux.trace")  # --trace only

MAX_TITLE = 120
MAX_BODY = 400


_UNREAD = re.compile(r"^\((\d{1,4})\)")  # Teams: "(3) Chat | Microsoft Teams"


def unread_count(title: str) -> int:
    m = _UNREAD.match(title or "")
    return int(m.group(1)) if m else 0


# Teams' toast text for a call or a started meeting, from its en-us string bundles [Verified 2026-12-11]. Teams
# gives the page every toast in one shape (title, text, picture), so the wording is all there is to go by; only
# whole texts count, so a chat message that merely mentions a meeting stays a chat (no pop-up).
_MEETING = re.compile(r"Meeting started|is calling you( from a group)?")


def meeting_or_call(title: str, body: str) -> bool:
    b = (body or "").strip()
    return bool(_MEETING.fullmatch(b)) or (bool(title) and b == f"{title.strip()} has started.")


def canberra_player() -> Callable[[str], int] | None:
    """Plays a sound-theme event ("message-new-instant") the way GNOME's own sounds play: the user's sound
    theme, volume and mute apply. Returns libcanberra's result (0 = playing). None without the library."""
    try:
        lib = ctypes.CDLL("libcanberra.so.0")
    except OSError:
        return None
    ctx = ctypes.c_void_p()
    if lib.ca_context_create(ctypes.byref(ctx)) != 0:
        return None

    def play(event_id: str) -> int:  # asynchronous; key/value pairs end with NULL
        return int(lib.ca_context_play(ctx, ctypes.c_uint32(0), b"event.id", event_id.encode(),
                                       b"application.name", b"M365 Linux", None))  # fmt: skip

    return play


_SOUNDS = {ServiceId.TEAMS: "message-new-instant", ServiceId.OUTLOOK: "message-new-email"}

# Teams web sends nothing before a meeting [Verified 2026-12-14 in its log: only "meeting started"]. The app's watcher
# in Outlook (``REMINDER_JS`` in infra/web.py) announces Outlook's own Reminders window with this tag.
REMINDER_TAG = "m365linux-meeting-reminder"


class DockIcon:
    """The mail alert on the dock's app icon (Ubuntu Dock, GNOME). The dock draws the icon its desktop entry names
    (Icon=m365linux), so the app cannot set it as it sets the tray's: an icon of that name in the user's icon
    folder wins over the installed one, and GNOME rescans icons whenever its app list reloads, which a file
    appearing in the user's applications folder triggers; the dock shows the change about 8 s later [Verified
    2026-12-14 on GNOME 46 + Ubuntu Dock; GNOME Shell's shell-app-cache.c, shell-app-system.c, st-icon-theme.c].
    Installed packages only (deb, rpm, Arch): the snap's entry names a file, and other builds have no entry."""

    SIZES = (48, 64, 512)  # the installed icon's folders (64, 512) and the dock's usual size

    def __init__(
        self,
        render: Callable[[ServiceId, int], QImage],
        data_home: str = "",
        installed: str = "/usr/share/icons/hicolor/512x512/apps/m365linux.png",
    ) -> None:
        self._render = render
        self._home = data_home or os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        self._enabled = os.path.exists(installed)
        self._shown: ServiceId | None = None
        self.clear()  # one a crash left behind

    def _file(self, size: int) -> str:
        return os.path.join(self._home, "icons", "hicolor", f"{size}x{size}", "apps", "m365linux.png")

    def show(self, service: ServiceId) -> None:
        if not self._enabled or self._shown is service:
            return  # the same alert again: no new app-list reload for GNOME
        try:
            for size in self.SIZES:
                os.makedirs(os.path.dirname(self._file(size)), exist_ok=True)
                if not self._render(service, size).save(self._file(size)):  # PNG, from the name
                    raise OSError("icon not written")
        except OSError:
            log.info("dock icon not changed")
            self.clear()
            return
        self._shown = service
        self._refresh()

    def clear(self) -> None:
        """Back to the installed icon (the user is back, the app quits or starts)."""
        self._shown = None
        if not self._enabled:
            return
        removed = False
        for size in self.SIZES:
            try:
                os.unlink(self._file(size))
                removed = True
            except FileNotFoundError:
                pass
            except OSError:
                log.info("dock icon not removed")
        if removed:
            self._refresh()

    def _refresh(self) -> None:
        try:
            os.utime(os.path.join(self._home, "icons"))  # GNOME compares this folder's time, not the files'
            apps = os.path.join(self._home, "applications")
            os.makedirs(apps, exist_ok=True)
            marker = os.path.join(apps, ".m365linux-dock-refresh")  # never a .desktop: no app ever appears
            open(marker, "w").close()
            os.unlink(marker)
        except OSError:
            log.info("dock icon refresh failed")


class LauncherBadge:
    """Unread count on the app's dock icon (Unity LauncherEntry: Ubuntu Dock, Dash to Dock, KDE). A rise
    while the app is in the background also marks it urgent, which makes the dock wiggle the icon. The
    dock drops the badge by itself when the app exits [Verified 2026-12-01 on Ubuntu Dock]."""

    def __init__(self, is_active: Callable[[], bool], snap: bool = False) -> None:
        # The dock finds the app by its desktop entry: snapd names the snap's <snap>_<app>.desktop, but with the .deb
        # installed too, GNOME files the snap's window under the .deb's entry (both say StartupWMClass=m365linux), so
        # the snap names both. Its unity7 rules allow this signal on numbered paths only [Verified 2026-12-21 on the
        # owner's dock, snapd 2.78]. shortcut: assumes the snap's own instance name; upgrade if parallel installs do.
        deb = "application://m365linux.desktop"
        self._path = "/com/canonical/unity/launcherentry/" + ("365" if snap else "m365linux")
        self._uris = ("application://m365linux_m365linux.desktop", deb) if snap else (deb,)
        self._count_mail = snap  # the snap's dock can't show the Outlook glyph (DockIcon): mail adds to the number
        self._is_active = is_active
        self._counts: dict[ServiceId, int] = {}
        self._mail = 0
        self._sent: tuple[int, bool] | None = None

    def on_title(self, service: ServiceId, title: str) -> None:
        before = self._total()
        self._counts[service] = unread_count(title)
        total = self._total()
        urgent = total > before or (self._sent is not None and self._sent[1])  # once set, kept until on_active
        self._send(total, urgent and not self._is_active())

    def alert(self, service: ServiceId | None = None) -> None:
        """A notification arrived: wiggle until the user comes back (Outlook puts no count in its title). In the
        snap, each mail also adds 1 to the number until then (owner's choice, 2026-12-21)."""
        if not self._is_active():
            if self._count_mail and service is ServiceId.OUTLOOK:
                self._mail += 1
            self._send(self._total(), True)

    def on_active(self) -> None:
        """The user came back: stop the wiggle, keep Teams' number; the mail counted meanwhile has been seen."""
        self._mail = 0
        if self._sent is not None and self._sent[1]:
            self._send(self._total(), False)

    def unread(self) -> int:
        """Teams' number, without the snap's mail."""
        return sum(self._counts.values())

    def _total(self) -> int:
        return self.unread() + self._mail

    def _send(self, total: int, urgent: bool) -> None:
        if self._sent == (total, urgent):
            return
        self._sent = (total, urgent)
        for uri in self._uris:
            m = QDBusMessage.createSignal(self._path, "com.canonical.Unity.LauncherEntry", "Update")
            m.setArguments([uri, {"count": total, "count-visible": total > 0, "urgent": urgent}])
            if not QDBusConnection.sessionBus().send(m):
                log.info("dock badge not sent (no session bus)")
                return


def _text(text: str, limit: int) -> str:
    # Cf too: bidi overrides (U+202E…) let a page spoof what a notification seems to say
    return "".join(c for c in strip_controls(text or "") if unicodedata.category(c) != "Cf")[:limit]


def plain(text: str, limit: int) -> str:
    """For the body, where the server reads markup. The title is plain text: GNOME escapes it itself."""
    return _text(text, limit).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# Notify(app_name, replaces_id, app_icon, summary, body, actions, hints, timeout). No actions: a click raises the app.
# Critical: only meetings and calls pop up, and GNOME keeps critical ones on screen until clicked.
_NOTIFY = b"(%s, @u 0, '', %s, %s, @as [], {'urgency': <@y 2>, 'desktop-entry': <'m365linux'>}, @i 8000)"


def _gio() -> ctypes.CDLL | None:
    try:
        gio = ctypes.CDLL("libgio-2.0.so.0")  # part of GLib, which Qt itself needs
    except OSError:
        return None
    p = ctypes.c_void_p
    gio.g_bus_get_sync.restype = p
    gio.g_bus_get_sync.argtypes = [ctypes.c_int, p, p]
    gio.g_variant_new_parsed.restype = p  # variadic: no argtypes
    gio.g_dbus_connection_call.restype = None
    gio.g_dbus_connection_call.argtypes = [p, *[ctypes.c_char_p] * 4, p, p, ctypes.c_int, ctypes.c_int, p, p, p]
    return gio


def gio_sender() -> Callable[[str, str], None] | None:
    """Desktop notifications at "critical" urgency (kept until clicked) over GLib's own session-bus connection.
    Qt sends its tray messages as "low", which GNOME never pops up (messageTray.js returns early for Urgency.LOW)
    [Verified 2026-12-11, GNOME 46], and PySide6 marshals no uint32 for a hand-made Notify (D-082; its ints become
    int32 or uint16). None without GIO or a session bus."""
    gio = _gio()
    bus = gio.g_bus_get_sync(2, None, None) if gio is not None else None  # 2: G_BUS_TYPE_SESSION
    if gio is None or not bus:
        return None

    def send(title: str, body: str) -> None:
        t, b = title.encode(errors="replace"), body.encode(errors="replace")  # %s must be UTF-8
        args = gio.g_variant_new_parsed(_NOTIFY, b"M365Linux", t, b)  # strings are copied, never parsed
        gio.g_dbus_connection_call(
            bus,
            b"org.freedesktop.Notifications",
            b"/org/freedesktop/Notifications",
            b"org.freedesktop.Notifications",
            b"Notify",
            args,
            None,
            0,
            -1,
            None,
            None,
            None,
        )

    return send


class TrayNotifier:
    def __init__(
        self,
        tray: QSystemTrayIcon,
        on_click: Callable[[ServiceId], None],
        icon_for: Callable[[ServiceId], QIcon] = lambda s: QIcon(),
        send: Callable[[str, str], None] | None = None,  # gio_sender(); Qt's tray message without one
        play: Callable[[str], object] | None = None,  # canberra_player(); silent without one
    ) -> None:
        self._tray = tray
        self._icon_for = icon_for
        self._send = send
        self._play = play
        self.on_shown: Callable[[ServiceId], None] = lambda s: None
        self._on_click = on_click
        self._enabled = True
        self._last: ServiceId | None = None
        self._logged = False
        tray.messageClicked.connect(self._clicked)

    # NotifyPort
    def available(self) -> bool:
        return self._send is not None or (
            QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages()
        )

    def set_enabled(self, on: bool) -> None:
        self._enabled = on

    # called by MOD-WEB's notification presenter
    def show(self, service: ServiceId, title: str, body: str, tag: str = "") -> bool:
        if not self._enabled:
            return False
        self._last = service
        reminder = service is ServiceId.OUTLOOK and tag == REMINDER_TAG
        if self._play is not None:
            self._play("alarm-clock-elapsed" if reminder else _SOUNDS.get(service, "message-new-instant"))
        popup = reminder or (service is ServiceId.TEAMS and meeting_or_call(title, body))
        trace.info("notification from %s: %s", service.value, "pop-up" if popup else "sound only")  # never its text
        if popup and self.available():
            title = _text(f"{cat.get_service(service).name}: {title}", MAX_TITLE)  # all come from "M365Linux"
            if self._send is not None:
                self._send(title, plain(body, MAX_BODY))
            else:
                self._tray.showMessage(title, plain(body, MAX_BODY), self._icon_for(service), 8000)
        elif popup and not self._logged:
            self._logged = True
            log.info("desktop notifications not available")
        self.on_shown(service)
        return True

    def _clicked(self) -> None:
        if self._last is not None:
            self._on_click(self._last)
