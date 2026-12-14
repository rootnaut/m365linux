"""Dock badge: unread count from page titles, wiggle (urgent) only for new messages in the background."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtWidgets")

from m365linux.domain.types import ServiceId
from m365linux.infra.notify import LauncherBadge, TrayNotifier, unread_count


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
    def __init__(self):
        self.active = False
        super().__init__(lambda: self.active)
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
    b.alert()
    b.on_title(ServiceId.TEAMS, "Chat | Microsoft Teams")  # a title with no count must not stop it
    b.on_active()
    b.active = True
    b.alert()  # app in front: no wiggle
    assert b.calls == [(0, True), (0, False)]
