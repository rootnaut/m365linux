"""Dock badge: unread count from page titles, wiggle (urgent) only for new messages in the background."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("PySide6.QtWidgets")

from m365linux.domain.types import ServiceId
from m365linux.infra.notify import DockIcon, LauncherBadge, TrayNotifier, unread_count


class _Tray:  # no real tray or notification server in tests
    class messageClicked:  # the Qt signal's name
        connect = staticmethod(lambda f: None)

    def __init__(self):
        self.shown: list[tuple[str, str]] = []

    def showMessage(self, title, body, icon, ms):
        self.shown.append((title, body))


def test_desktop_notification_names_the_app_and_only_the_body_is_markup(monkeypatch):
    """GNOME escapes the title itself ("R&amp;D" would show as typed) but reads markup in the body."""
    tray = _Tray()
    n = TrayNotifier(tray, lambda s: None)  # type: ignore[arg-type]
    monkeypatch.setattr(n, "available", lambda: True)
    monkeypatch.setattr("m365linux.infra.notify.meeting_or_call", lambda title, body: True)
    assert n.show(ServiceId.TEAMS, "Weekly sync", "Meeting started")
    assert n.show(ServiceId.TEAMS, "R&D \u202e<b>", "a <i>b</i> & c")
    assert tray.shown == [
        ("Teams: Weekly sync", "Meeting started"),
        ("Teams: R&D <b>", "a &lt;i&gt;b&lt;/i&gt; &amp; c"),
    ]


def test_gio_sender_is_used_when_there_is_one():
    """Qt's tray message is "low" urgency, which GNOME never pops up; the GIO sender is used instead."""
    tray, sent, shown = _Tray(), [], []
    n = TrayNotifier(tray, lambda s: None, send=lambda t, b: sent.append((t, b)))  # type: ignore[arg-type]
    n.on_shown = shown.append
    assert n.available() and n.show(ServiceId.TEAMS, "Anna", "is calling you")
    assert sent == [("Teams: Anna", "is calling you")] and tray.shown == [] and shown == [ServiceId.TEAMS]


def _notifier():
    tray, sent, played, shown = _Tray(), [], [], []
    n = TrayNotifier(tray, lambda s: None, send=lambda t, b: sent.append((t, b)), play=played.append)  # type: ignore[arg-type]
    n.on_shown = shown.append
    return n, tray, sent, played, shown


@pytest.mark.parametrize(
    "title, body",
    [
        ("Weekly sync", "Meeting started"),
        ("Weekly sync", "Weekly sync has started."),
        ("Anna Smith", "is calling you"),
        ("Project team", "is calling you from a group"),
    ],
)
def test_teams_meetings_and_calls_pop_up_on_the_desktop_with_a_sound(title, body):
    """Teams' own English wording for these toasts (its en-us string bundles), matched as a whole."""
    n, _tray, sent, played, shown = _notifier()
    assert n.show(ServiceId.TEAMS, title, body)
    assert sent == [(f"Teams: {title}", body)] and played == ["message-new-instant"] and shown == [ServiceId.TEAMS]


@pytest.mark.parametrize(
    "title, body",
    [
        ("Anna", "hi"),
        ("Anna", "Meeting started at 10, are you coming?"),
        ("Anna", "he is calling you"),
        ("Anna", "The rollout has started."),
        ("Anna", "in 5 minutes"),  # a reply in a chat; not enough to tell a reminder from it
    ],
)
def test_teams_chats_only_play_a_sound_never_a_desktop_popup(title, body):
    """The owner's rule: no Teams chat on the desktop. The sound, tray blink and dock wiggle still happen."""
    n, tray, sent, played, shown = _notifier()
    assert n.show(ServiceId.TEAMS, title, body)
    assert sent == [] and tray.shown == [] and played == ["message-new-instant"] and shown == [ServiceId.TEAMS]


def test_outlook_mail_plays_the_mail_sound_without_a_popup():
    n, _tray, sent, played, shown = _notifier()
    assert n.show(ServiceId.OUTLOOK, "Ben", "Is calling you")  # mail is never a meeting pop-up
    assert sent == [] and played == ["message-new-email"] and shown == [ServiceId.OUTLOOK]


def test_outlook_meeting_reminder_pops_up_with_the_alarm_sound():
    """Teams web sends nothing before a meeting; the app's watcher in Outlook turns Outlook's own Reminders window
    into a desktop pop-up (owner 2026-12-14: "important", 15 minutes before)."""
    from m365linux.infra.notify import REMINDER_TAG

    n, _tray, sent, played, shown = _notifier()
    assert n.show(ServiceId.OUTLOOK, "Reminder", "Weekly sync · In 15 min", REMINDER_TAG)
    assert sent == [("Outlook: Reminder", "Weekly sync · In 15 min")] and played == ["alarm-clock-elapsed"]
    assert shown == [ServiceId.OUTLOOK]
    # Only Outlook's watcher tag counts: the same tag from Teams, or a mail titled "Reminder", stays sound only.
    n, _tray, sent, played, _shown = _notifier()
    assert n.show(ServiceId.TEAMS, "Reminder", "x", REMINDER_TAG) and n.show(ServiceId.OUTLOOK, "Reminder", "x")
    assert sent == [] and played == ["message-new-instant", "message-new-email"]


def test_sound_player_survives_a_sound_the_theme_lacks():
    from m365linux.infra.notify import canberra_player

    play = canberra_player()
    if play is None:
        pytest.skip("no libcanberra")
    assert play("m365linux-no-such-sound") != 0  # an error code from libcanberra, and no crash


def test_gio_notify_arguments_have_the_signature_servers_expect():
    import ctypes

    from m365linux.infra import notify

    gio = notify._gio()
    if gio is None:
        pytest.skip("no libgio")
    p = ctypes.c_void_p
    gio.g_variant_get_type_string.restype = ctypes.c_char_p
    gio.g_variant_get_type_string.argtypes = [p]
    gio.g_variant_get_child_value.restype = p
    gio.g_variant_get_child_value.argtypes = [p, ctypes.c_size_t]
    gio.g_variant_get_string.restype = ctypes.c_char_p
    gio.g_variant_get_string.argtypes = [p, p]
    gio.g_variant_print.restype = p
    gio.g_variant_print.argtypes = [p, ctypes.c_bool]
    title = 'Teams: it\'s "x" %s <b>'  # quotes and a format sign arrive as typed
    v = gio.g_variant_new_parsed(notify._NOTIFY, b"M365Linux", title.encode(), b"a &amp; b")
    assert gio.g_variant_get_type_string(v) == b"(susssasa{sv}i)"  # org.freedesktop.Notifications.Notify
    part = lambda i: gio.g_variant_get_child_value(v, i)  # noqa: E731
    assert [gio.g_variant_get_string(part(i), None).decode() for i in (0, 3, 4)] == ["M365Linux", title, "a &amp; b"]
    hints = ctypes.string_at(gio.g_variant_print(part(6), False)).decode()
    assert hints == "{'urgency': <byte 0x02>, 'desktop-entry': <'m365linux'>}"  # critical: stays until clicked


@pytest.mark.parametrize(
    "title, n",
    [("(3) Chat | Microsoft Teams", 3), ("Chat | Microsoft Teams", 0), ("", 0), ("x (3)", 0), ("(12345) x", 0)],
)
def test_unread_count(title, n):
    assert unread_count(title) == n


class Recording(LauncherBadge):
    def __init__(self, snap=False):
        self.active = False
        super().__init__(lambda: self.active, snap)
        self.calls: list[tuple[int, bool]] = []

    def _send(self, total, urgent):  # no D-Bus in tests
        if self._sent != (total, urgent):
            self._sent = (total, urgent)
            self.calls.append((total, urgent))


def test_new_message_in_background_wiggles_until_user_returns():
    b = Recording()
    b.on_title(ServiceId.TEAMS, "(1) Chat | Microsoft Teams")
    b.on_title(ServiceId.TEAMS, "(2) Chat | Microsoft Teams")
    b.on_active()
    b.on_title(ServiceId.TEAMS, "Chat | Microsoft Teams")
    assert b.calls == [(1, True), (2, True), (2, False), (0, False)]


def test_no_wiggle_while_app_is_in_front_and_closed_page_clears():
    b = Recording()
    b.active = True
    b.on_title(ServiceId.TEAMS, "(4) Chat | Microsoft Teams")
    b.on_title(ServiceId.TEAMS, "")  # page closed
    assert b.calls == [(4, False), (0, False)]


def test_outlook_notification_wiggles_without_a_title_count_until_user_returns():
    b = Recording()
    b.alert(ServiceId.OUTLOOK)  # the .deb shows the Outlook glyph instead (DockIcon): no number for mail
    b.on_title(ServiceId.TEAMS, "Chat | Microsoft Teams")  # a title with no count must not stop it
    b.on_active()
    b.active = True
    b.alert()  # app in front: no wiggle
    assert b.calls == [(0, True), (0, False)]


def test_snap_counts_mail_received_while_away_until_the_user_returns():
    b = Recording(snap=True)
    b.on_title(ServiceId.TEAMS, "(2) Chat | Microsoft Teams")
    b.alert(ServiceId.OUTLOOK)
    b.alert(ServiceId.TEAMS)  # a chat: Teams' own title count already has it
    b.alert(ServiceId.OUTLOOK)
    b.on_title(ServiceId.OUTLOOK, "Mail - Outlook")  # no count in Outlook's title: the mail stays counted
    b.on_active()
    b.active = True
    b.alert(ServiceId.OUTLOOK)  # read in front: not counted
    assert b.calls == [(2, True), (3, True), (4, True), (2, False)]


def test_badge_names_the_snaps_own_desktop_entry_on_a_path_its_rules_allow():
    deb, snap = LauncherBadge(lambda: False), LauncherBadge(lambda: False, snap=True)
    assert deb._uris == ("application://m365linux.desktop",)
    assert deb._path == "/com/canonical/unity/launcherentry/m365linux"
    # snapd's name for snap/gui/m365linux.desktop, and the .deb's: GNOME's choice for the window when both are installed
    assert snap._uris == ("application://m365linux_m365linux.desktop", "application://m365linux.desktop")
    assert re.fullmatch(r"/com/canonical/unity/launcherentry/[0-9][^/]*", snap._path)  # unity7: launcherentry/[0-9]*


# ---------------------------------------------------------------- dock icon (GNOME, installed packages)
def _dock(tmp_path, installed=True):
    from PySide6.QtGui import QImage

    marker = tmp_path / "installed.png"
    if installed:
        marker.write_bytes(b"png")
    rendered = []

    def render(service, size):
        rendered.append((service, size))
        img = QImage(size, size, QImage.Format.Format_ARGB32)
        img.fill(0)
        return img

    return DockIcon(render, data_home=str(tmp_path / "share"), installed=str(marker)), rendered


def _overrides(tmp_path):
    return sorted(p.parent.parent.name for p in (tmp_path / "share/icons").glob("hicolor/*/apps/m365linux.png"))


def test_dock_icon_shows_the_alert_until_the_user_is_back(tmp_path):
    d, rendered = _dock(tmp_path)
    (tmp_path / "share/icons").mkdir(parents=True)
    import os

    os.utime(tmp_path / "share/icons", (0, 0))
    d.show(ServiceId.OUTLOOK)
    assert _overrides(tmp_path) == ["48x48", "512x512", "64x64"]
    assert (tmp_path / "share/icons").stat().st_mtime > 0  # GNOME compares this folder's time
    assert list((tmp_path / "share/applications").iterdir()) == []  # the refresh marker never stays
    d.show(ServiceId.OUTLOOK)  # the same alert again: nothing rewritten, no new reload for GNOME
    assert len(rendered) == 3
    d.show(ServiceId.TEAMS)
    assert len(rendered) == 6
    d.clear()
    assert _overrides(tmp_path) == []


def test_dock_icon_left_by_a_crash_is_removed_at_start(tmp_path):
    d, _ = _dock(tmp_path)
    d.show(ServiceId.TEAMS)
    _dock(tmp_path)  # the next start
    assert _overrides(tmp_path) == []


def test_dock_icon_only_for_installed_packages(tmp_path):
    d, rendered = _dock(tmp_path, installed=False)  # snap, AppImage, archive: their entries name no theme icon
    d.show(ServiceId.OUTLOOK)
    assert rendered == [] and not (tmp_path / "share").exists()


def test_dock_icon_write_failure_leaves_nothing_behind(tmp_path):
    d, _ = _dock(tmp_path)
    (tmp_path / "share/icons/hicolor/512x512").mkdir(parents=True)
    (tmp_path / "share/icons/hicolor/512x512/apps").write_text("not a folder")  # the last size cannot be written
    d.show(ServiceId.OUTLOOK)
    assert _overrides(tmp_path) == []
