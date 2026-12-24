"""MOD-UI / MOD-DLG with pytest-qt: safe defaults, at-most-once answers, sidebar and views."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QLabel, QMessageBox, QPlainTextEdit, QWidget

from m365linux.app.types import SidebarItem, SidebarModel
from m365linux.domain.msg import message
from m365linux.domain.types import MessageKey, OrgHosts, PermissionType, ServiceId
from m365linux.ui.dialogs import Dialogs

pytestmark = pytest.mark.engine


class Commands:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append((name, *a))


@pytest.fixture
def dialogs(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    return Dialogs(parent)


def test_page_tooltips_are_not_shown(qtbot, qapp):
    """A link's description tooltip covered Teams' reaction bar: page tooltips are never shown. Qt's own
    tooltip event is sent directly, so the real mouse on a desktop can't disturb the test."""
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QToolTip

    from m365linux.ui.window import WebView

    v = WebView()
    qtbot.addWidget(v)
    v.resize(400, 300)
    v.show()
    qtbot.waitExposed(v)
    v.setToolTip("link preview text")  # what Qt WebEngine does for an element's title
    p = QPoint(100, 150)
    qapp.sendEvent(v, QHelpEvent(QEvent.Type.ToolTip, p, v.mapToGlobal(p)))
    assert not QToolTip.isVisible()  # checked at once: Qt itself closes a tip the real pointer isn't on


LINK = "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF"


def test_link_menu_puts_download_first(qtbot):  # ADR-0018
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QMenu

    from m365linux.ui.window import link_menu

    menu = QMenu()
    back, save, copy = QAction("Back", menu), QAction("Save link", menu), QAction("Copy link address", menu)
    menu.addActions([back, save, copy])
    got = []
    link_menu(menu, save, LINK, got.append)
    acts = menu.actions()
    assert acts[0].text() == "Download" and acts[1].isSeparator() and save not in acts and copy in acts
    acts[0].trigger()
    assert got == [LINK]


def test_right_click_offers_download_only_on_links(qtbot, monkeypatch):  # the real menu, on the test display
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QMenu

    from m365linux.ui.window import WebView

    shown = []
    monkeypatch.setattr(QMenu, "popup", lambda self, *a: shown.append(self))
    v = WebView()
    qtbot.addWidget(v)
    v.resize(400, 300)
    v.show()
    qtbot.waitExposed(v)
    got = []
    v.on_download = got.append
    with qtbot.waitSignal(v.loadFinished, timeout=15000):
        v.setHtml(f'<a href="{LINK}" style="font-size:60px">Deck</a><p style="margin-top:120px">plain text</p>')
    qtbot.wait(300)

    def right_click(y):
        before = len(shown)
        QTest.mouseClick(v.focusProxy(), Qt.MouseButton.RightButton, pos=QPoint(30, y))
        qtbot.waitUntil(lambda: len(shown) > before, timeout=5000)
        return shown[-1]

    on_link = right_click(30)
    texts = [a.text() for a in on_link.actions()]
    assert texts[0] == "Download" and "Save link" not in texts
    on_link.actions()[0].trigger()
    assert got == [LINK]
    assert "Download" not in [a.text() for a in right_click(240).actions()]


def _box(d: Dialogs) -> QMessageBox:
    box = d._open[-1]
    assert isinstance(box, QMessageBox)
    return box


class TestDialogs:
    def test_permission_default_is_deny_and_answers_once(self, dialogs):
        answers = []
        dialogs.ask_permission(ServiceId.TEAMS, frozenset({PermissionType.MIC}), "teams.microsoft.com",
                               lambda g, r: answers.append((g, r)))  # fmt: skip
        box = _box(dialogs)
        assert box.defaultButton().text() == "Deny" and box.escapeButton().text() == "Deny"
        box.escapeButton().click()
        box.done(0)
        assert answers == [(False, False)]

    def test_allow_with_remember(self, dialogs):
        answers = []
        dialogs.ask_permission(ServiceId.TEAMS, frozenset({PermissionType.CAMERA}), "teams.microsoft.com",
                               lambda g, r: answers.append((g, r)))  # fmt: skip
        box = _box(dialogs)
        box.checkBox().setChecked(True)
        next(b for b in box.buttons() if b.text() == "Allow").click()
        assert answers == [(True, True)]

    def test_remember_hidden_for_screen(self, dialogs):
        dialogs.ask_permission(ServiceId.TEAMS, frozenset({PermissionType.SCREEN}), "h", lambda g, r: None)
        assert _box(dialogs).checkBox().isHidden()

    def test_dismiss_all_never_answers(self, dialogs):
        answers = []
        dialogs.confirm_org(OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com"), answers.append)
        dialogs.confirm_sign_out(answers.append)
        dialogs.dismiss_all()
        assert answers == [] and dialogs._open == []

    def test_dangerous_download_warns_first_with_cancel_default(self, dialogs):
        answers = []
        dialogs.confirm_download("run.sh", True, "/tmp", answers.append)
        box = _box(dialogs)
        assert box.defaultButton().text() == "Cancel"
        box.defaultButton().click()
        assert answers == [None]

    def test_plain_text_only(self, dialogs):
        dialogs.show_message(message(MessageKey.DOWNLOAD_FAILED, name="<b>x</b>"))
        from PySide6.QtCore import Qt

        assert _box(dialogs).textFormat() is Qt.TextFormat.PlainText


class TestWindow:
    def make(self, qtbot):
        from PySide6.QtGui import QIcon

        from m365linux.ui.window import MainWindow

        cmd = Commands()
        w = MainWindow(cmd, lambda p: None, lambda p: None, QIcon())
        qtbot.addWidget(w)
        return w, cmd

    def test_sidebar_and_shortcut_commands(self, qtbot):
        w, cmd = self.make(qtbot)
        vm = SidebarModel((SidebarItem(ServiceId.TEAMS, "Teams", True, True, False),
                           SidebarItem(ServiceId.ONEDRIVE, "OneDrive", False, False, False)), signed_in=True)  # fmt: skip
        w.update_sidebar(vm)
        assert [b.text() for _, b in w._buttons] == ["Teams", "OneDrive"]
        assert not w._buttons[1][1].isEnabled() and w._signout.isEnabled()
        w._buttons[0][1].click()
        w._select_nth(1)
        assert ("select_service", ServiceId.TEAMS) in cmd.calls and ("select_service", ServiceId.ONEDRIVE) in cmd.calls

    def test_welcome_sign_in_and_offline_retry(self, qtbot):
        from PySide6.QtWidgets import QPushButton

        w, cmd = self.make(qtbot)
        w.show_welcome()
        next(b for b in w.welcome.findChildren(QPushButton) if b.text() == "Sign in").click()
        w.show_offline(ServiceId.OUTLOOK)
        w._offline_retry.click()
        assert ("sign_in",) in cmd.calls and ("retry", ServiceId.OUTLOOK) in cmd.calls

    def test_message_bar_action_runs_once(self, qtbot):
        w, _ = self.make(qtbot)
        ran = []
        w.show_message(message(MessageKey.ORG_NOT_FOUND), action=lambda: ran.append(1))
        w.bar._action.click()
        w.bar._action.click()
        assert ran == [1]

    def test_message_bar_text_can_be_copied(self, qtbot):
        # The snap message carries a command to run in a terminal (ADR-0019).
        w, _ = self.make(qtbot)
        assert w.bar._text.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse

    def test_unknown_page_shows_nothing(self, qtbot):
        w, _ = self.make(qtbot)
        w.show_service(ServiceId.TEAMS, 99)
        w.show_popup(99, "login.microsoftonline.com")
        assert w._views == {} and w._popups == {}

    def test_scale_change_hook_runs_only_when_the_ratio_really_changed(self, qtbot):
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication

        w, _ = self.make(qtbot)
        calls = []
        w.on_scale_changed = lambda: calls.append(1)
        QApplication.sendEvent(w, QEvent(QEvent.Type.DevicePixelRatioChange))
        assert calls == []  # same ratio as at start
        w._start_dpr = w.devicePixelRatioF() * 2  # as if started on a 2x screen, then docked to a 1x one
        QApplication.sendEvent(w, QEvent(QEvent.Type.DevicePixelRatioChange))
        assert calls == [1]


# ---------------------------------------------------------------- M4: screen picker, permission manager
class FakeMediaRequest:
    def __init__(self):
        from PySide6.QtCore import QStringListModel

        self._screens = QStringListModel(["Screen 1"])
        self._windows = QStringListModel(["Terminal", "Editor"])
        self.calls = []

    def screensModel(self):
        return self._screens

    def windowsModel(self):
        return self._windows

    def selectScreen(self, idx):
        self.calls.append(("screen", idx.row()))

    def selectWindow(self, idx):
        self.calls.append(("window", idx.row()))

    def cancel(self):
        self.calls.append(("cancel",))


class TestScreenPicker:
    def picker(self, dialogs):
        req, done = FakeMediaRequest(), []
        dialogs.pick_screen(1, req, "teams.microsoft.com", lambda c: done.append((c, list(req.calls))))
        return dialogs._open[-1], req, done

    def test_share_disabled_until_selection_and_cancel_default(self, dialogs):
        p, req, done = self.picker(dialogs)
        assert not p.share.isEnabled()
        p.reject()
        assert req.calls == [("cancel",)] and done == [(False, [("cancel",)])]

    def test_window_choice_reports_before_selecting(self, dialogs):
        p, req, done = self.picker(dialogs)
        p.tabs.setCurrentIndex(1)
        p.windows.setCurrentIndex(req.windowsModel().index(1, 0))
        assert p.share.isEnabled()
        p.share.click()
        assert done == [(True, [])] and req.calls == [("window", 1)]  # done(True) came first

    def test_dismiss_cancels_the_request_exactly_once(self, dialogs):
        _p, req, _done = self.picker(dialogs)
        dialogs.dismiss_all()
        assert req.calls == [("cancel",)]


class TestPermissionManager:
    def test_lists_and_revokes(self, qtbot):
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QPushButton

        from m365linux.domain.types import Origin, RememberedPermissions
        from m365linux.ui.dialogs import PermissionsDialog
        from m365linux.ui.window import MainWindow

        o = Origin("https", "teams.microsoft.com", 443)
        state = {"r": RememberedPermissions(frozenset({(o, PermissionType.MIC, True)}))}
        cmd = Commands()

        def revoke(origin, ptype):
            cmd.calls.append(("revoke", origin, ptype))
            state["r"] = RememberedPermissions()

        w = MainWindow(cmd, lambda p: None, lambda p: None, QIcon(), remembered=lambda: state["r"])
        qtbot.addWidget(w)
        d = PermissionsDialog(w, lambda: state["r"], revoke)
        qtbot.addWidget(d)
        btn = next(b for b in d.findChildren(QPushButton) if b.text() == "Revoke")
        assert "Microphone for teams.microsoft.com: allowed" in btn.accessibleName()
        btn.click()
        assert cmd.calls == [("revoke", "https://teams.microsoft.com", PermissionType.MIC)]
        from PySide6.QtWidgets import QLabel

        qtbot.waitUntil(lambda: not [b for b in d.findChildren(QPushButton) if b.text() == "Revoke"], timeout=2000)
        assert any(lbl.text() == "Nothing is remembered." for lbl in d.findChildren(QLabel))


# ---------------------------------------------------------------- D-086 redesign: top tabs, auto-hide, theme
class TestRedesign:
    def make(self, qtbot, **kw):
        from PySide6.QtGui import QIcon

        from m365linux.ui.window import MainWindow

        cmd = Commands()
        w = MainWindow(cmd, lambda p: None, lambda p: None, QIcon(), animate=False, **kw)
        qtbot.addWidget(w)
        return w, cmd

    def test_tabs_live_in_the_top_bar_with_names_and_shortcuts(self, qtbot):
        w, _ = self.make(qtbot)
        vm = SidebarModel((SidebarItem(ServiceId.TEAMS, "Teams", True, True, False),
                           SidebarItem(ServiceId.OUTLOOK, "Outlook", True, False, True)), signed_in=False)  # fmt: skip
        w.update_sidebar(vm)
        tabs = [b for _, b in w._buttons]
        assert all(b.parent() is w.topbar for b in tabs)
        assert tabs[1].accessibleName() == "Outlook, offline (Ctrl+2)" and not w._signout.isEnabled()

    def test_frameless_window_has_its_own_controls_and_resize_edge(self, qtbot):
        from PySide6.QtCore import Qt

        from m365linux.ui.window import RESIZE_BORDER

        w, _ = self.make(qtbot)
        w.resize(800, 600)
        w.show()
        assert w.windowFlags() & Qt.WindowType.FramelessWindowHint
        assert all(b.parent() is w.topbar for b in (w._min, w._max, w._close))
        f = w.frame
        assert f.edges_at(0, 300) == Qt.Edge.LeftEdge
        assert f.edges_at(f.width() - 1, f.height() - 1) == Qt.Edge.RightEdge | Qt.Edge.BottomEdge
        assert f.edges_at(400, 300) == Qt.Edge(0)  # inside: no resize
        f.setCursor(Qt.CursorShape.SizeFDiagCursor)  # pointer was on the edge, then moved inward
        assert w.topbar.cursor().shape() is Qt.CursorShape.ArrowCursor
        assert w.stack.cursor().shape() is Qt.CursorShape.ArrowCursor
        w._max.click()
        qtbot.waitUntil(w.isMaximized, timeout=1000)
        assert w._outer.contentsMargins().left() == 0 and f.edges_at(0, 300) == Qt.Edge(0)
        assert w._max.toolTip() == "Restore"
        w._max.click()
        qtbot.waitUntil(lambda: not w.isMaximized(), timeout=1000)
        assert w._outer.contentsMargins().left() == RESIZE_BORDER and w._max.toolTip() == "Maximise"

    def test_bringing_back_keeps_a_maximised_window_maximised(self, qtbot):
        w, _ = self.make(qtbot)
        w.showMaximized()
        qtbot.waitUntil(w.isMaximized, timeout=1000)
        w.showMinimized()
        w.bring_to_front()
        qtbot.waitUntil(lambda: not w.isMinimized(), timeout=1000)
        assert w.isMaximized()
        w.hide()  # closed to the tray, then "Show"
        w.bring_to_front()
        assert w.isVisible() and w.isMaximized()

    def test_close_button_closes_like_the_system_close(self, qtbot):
        w, cmd = self.make(qtbot)
        w.show()
        w._close.click()  # no tray in the test display: closing quits through the app, as before
        assert [c[0] for c in cmd.calls] == ["quit"]

    def test_tray_shows_mail_and_unread_only_while_closed(self, qtbot, monkeypatch):
        from PySide6.QtCore import QEvent

        from m365linux.ui import icons

        drawn = []
        real = icons.tray_icon
        monkeypatch.setattr(icons, "tray_icon", lambda *a: drawn.append(a) or real(*a))
        w, _ = self.make(qtbot)
        plain = w.windowIcon().cacheKey()
        w.show()
        w.attention(ServiceId.OUTLOOK)  # behind other windows: the dock's job
        w.set_unread(3)
        w.showMinimized()
        assert w.tray.icon().cacheKey() == plain and not drawn
        w.hide()  # closed to the tray
        assert drawn[-1] == (True, 3) and w.tray.icon().cacheKey() != plain
        w.set_unread(0)
        assert drawn[-1] == (True, 0)
        w.show()
        assert w.tray.icon().cacheKey() == plain
        w.isActiveWindow = lambda: True  # no window manager under Xvfb to activate it
        w.changeEvent(QEvent(QEvent.Type.ActivationChange))
        w.attention(ServiceId.OUTLOOK)  # in front: nothing to flag
        w.hide()
        assert drawn[-1] == (False, 0)

    def test_autohide_collapses_reveals_and_alt(self, qtbot):

        w, _ = self.make(qtbot)
        w.show()
        w.set_tab_bar("autohide")
        assert w.topbar.maximumHeight() == 0 and w.strip.isVisibleTo(w)
        w.reveal_tabs()
        qtbot.waitUntil(lambda: w.topbar.maximumHeight() > 0, timeout=1000)
        w._collapse_if_idle()
        qtbot.waitUntil(lambda: w.topbar.maximumHeight() == 0, timeout=1000)
        w._reveal_briefly()  # F10 shortcut
        qtbot.waitUntil(lambda: w.topbar.maximumHeight() > 0, timeout=1000)
        assert w._hide_timer.isActive()
        w.set_tab_bar("fixed")
        assert w.topbar.maximumHeight() > 1000 and not w.strip.isVisibleTo(w)

    def test_settings_dialog_saves_through_the_command_port(self, qtbot):
        from m365linux.domain.types import Settings
        from m365linux.ui.dialogs import SettingsDialog

        w, cmd = self.make(qtbot)
        saved = []
        d = SettingsDialog(w, Settings(), saved.append, lambda done: None)
        qtbot.addWidget(d)
        d.autohide.setChecked(True)
        d.visible[ServiceId.WORD].setChecked(False)
        d.suspend.setValue(5)
        d._save()
        s = saved[0]
        assert s.tab_bar == "autohide" and ServiceId.WORD not in s.visible and s.suspend_delay_s == 300
        w.open_settings()  # wiring: save → apply_settings + tab mode
        dlg = [c for c in w.findChildren(SettingsDialog) if c is not d][-1]
        dlg.autohide.setChecked(True)
        dlg._save()
        assert cmd.calls[-1][0] == "apply_settings" and cmd.calls[-1][1]["tab_bar"] == "autohide"
        assert w.topbar.maximumHeight() == 0

    def test_settings_check_for_updates_button(self, qtbot):
        from m365linux.domain.types import Settings
        from m365linux.ui.dialogs import SettingsDialog

        w, cmd = self.make(qtbot)
        asked = []
        d = SettingsDialog(w, Settings(), lambda s: None, asked.append)  # the window owns it: deleted below
        d.check.click()
        assert not d.check.isEnabled() and d.check_result.text() == "Checking…"
        for answer, text in (((None, False), "Couldn't check. Try again later."), ((None, True), "You're up to date."),
                             (("9.9.9", True), "Version 9.9.9 is available.")):  # fmt: skip
            asked[-1](*answer)
            assert d.check.isEnabled() and d.check_result.text() == text
            d.check.click()
        d.close()
        d.deleteLater()
        qtbot.wait(10)
        asked[-1](None, True)  # an answer after the dialog closed is dropped
        w.open_settings()  # wiring: the button asks through the command port
        dlg = [c for c in w.findChildren(SettingsDialog) if c is not d][-1]
        dlg.check.click()
        assert cmd.calls[-1][0] == "check_updates"

    def test_settings_codec_switch_in_the_snap_only(self, qtbot):
        from m365linux.domain.types import Settings
        from m365linux.ui.dialogs import OPENH264_NOTICE, SettingsDialog

        class Codec:
            on, asked = False, []

            def ready(self):
                return self.on

            def turn_on(self, done):
                self.asked.append(done)

            def turn_off(self):
                self.on = False

        w, _ = self.make(qtbot)
        assert not hasattr(SettingsDialog(w, Settings(), lambda s: None, lambda done: None), "codec_button")
        c = Codec()
        d = SettingsDialog(w, Settings(), lambda s: None, lambda done: None, c)
        assert OPENH264_NOTICE == "OpenH264 Video Codec provided by Cisco Systems, Inc."  # Cisco's exact text
        assert any(lbl.text() == OPENH264_NOTICE for lbl in d.findChildren(QLabel))
        assert d.codec_button.text() == "Turn on"
        d.codec_button.click()
        assert not d.codec_button.isEnabled() and d.codec_result.text() == "Downloading…"
        c.asked[-1](False)
        assert d.codec_button.text() == "Turn on" and d.codec_result.text() == "Couldn't download. Try again later."
        d.codec_button.click()
        c.on = True
        c.asked[-1](True)
        assert d.codec_button.text() == "Turn off" and d.codec_result.text() == "Restart the app to share your screen."
        d.codec_button.click()
        assert not c.on and d.codec_button.text() == "Turn on"
        assert d.codec_result.text() == "Restart the app to stop using it."
        d._show_codec_license()
        terms = [t.toPlainText() for t in d.findChildren(QPlainTextEdit)]
        assert any(OPENH264_NOTICE in t and "AVC/H.264 Patent Portfolio License Conditions" in t for t in terms)

    def test_dark_theme_switch(self, qtbot):
        from m365linux.ui.theme import DARK

        w, _ = self.make(qtbot)
        w.apply_theme(DARK)
        assert DARK.window in w.styleSheet() and w.topbar.logo.pixmap() is not None


def test_theme_text_contrast_meets_wcag_aa():
    from m365linux.ui.theme import DARK, LIGHT, contrast

    for t in (LIGHT, DARK):
        for fg, bg in ((t.text, t.window), (t.text, t.surface), (t.muted, t.surface), (t.muted, t.window),
                       (t.on_accent, t.accent), (t.accent_text, t.selected), (t.accent_text, t.surface),
                       (t.warning_text, t.warning_bg), (t.text, t.hover), (t.bar_text, t.bar),
                       (t.bar_muted, t.bar), (t.bar_text, t.bar_selected), (t.bar_text, t.bar_hover)):  # fmt: skip
            assert contrast(fg, bg) >= 4.5, (t.dark, fg, bg)


def test_icons_and_logo_render():
    from m365linux.ui import icons

    for name in icons._PATHS:
        assert not icons.icon(name, "#000000").isNull()
    assert set(icons.SERVICE_ICON) == set(ServiceId)
    assert not icons.logo_pixmap(64).isNull()
    # each desktop scale gets an exact-size pixmap, not a resampled one (blurry icons at 125%)
    assert icons.icon("chat", "#000000", size=20).pixmap(QSize(20, 20), 1.25).width() == 25
    assert icons.logo_pixmap(20, 1.25).width() == 25
    assert icons.pixmap("grid", "#000000", 48, 1.25).width() == 60


# ---------------------------------------------------------------- D-087 catalogue gaps: security keys, popups, tray
class FakeAuthRequest(__import__("PySide6.QtCore", fromlist=["QObject"]).QObject):
    from PySide6.QtCore import Signal

    stateChanged = Signal(object)

    def __init__(self, state, pin=None, failure=None):
        super().__init__()
        self._state, self._pin, self._failure = state, pin, failure
        self.calls = []

    def state(self):
        return self._state

    def relyingPartyId(self):
        return "login.microsoft.com"

    def userNames(self):
        return ["anna@contoso.com", "ben@contoso.com"]

    def pinRequest(self):
        return self._pin

    def requestFailureReason(self):
        return self._failure

    def setSelectedAccount(self, a):
        self.calls.append(("account", a))

    def setPin(self, p):
        self.calls.append(("pin", p))

    def retry(self):
        self.calls.append(("retry",))

    def cancel(self):
        self.calls.append(("cancel",))

    def go(self, state):
        self._state = state
        self.stateChanged.emit(state)


class TestSecurityKeyDialog:
    def make(self, qtbot, req):
        from m365linux.ui.authui import SecurityKeyDialog

        d = SecurityKeyDialog(req, None)
        qtbot.addWidget(d)
        return d

    def pin(self, reason="Challenge", error="NoError", remaining=8):
        from types import SimpleNamespace

        from m365linux.ui.authui import PinErr, PinReason

        return SimpleNamespace(reason=getattr(PinReason, reason), error=getattr(PinErr, error),
                               minPinLength=4, remainingAttempts=remaining)  # fmt: skip

    def test_account_choice(self, qtbot):
        from m365linux.ui.authui import St

        req = FakeAuthRequest(St.SelectAccount)
        d = self.make(qtbot, req)
        assert d._accounts.count() == 2 and d.windowTitle() == "Security key — login.microsoft.com"
        d._ok.click()
        assert req.calls == [("account", "anna@contoso.com")]

    def test_pin_is_handed_over_and_cleared(self, qtbot):
        from m365linux.ui.authui import St

        req = FakeAuthRequest(St.CollectPin, pin=self.pin())
        d = self.make(qtbot, req)
        assert d._pin.isVisibleTo(d) and not d._pin2.isVisibleTo(d)
        d._pin.setText("123456")
        d._ok.click()
        assert req.calls == [("pin", "123456")] and d._pin.text() == ""

    def test_enter_in_pin_field_continues(self, qtbot):
        from PySide6.QtCore import Qt

        from m365linux.ui.authui import St

        req = FakeAuthRequest(St.CollectPin, pin=self.pin())
        d = self.make(qtbot, req)
        d.show()
        d._pin.setText("123456")
        qtbot.keyClick(d._pin, Qt.Key.Key_Return)
        assert req.calls == [("pin", "123456")]
        # Explicit, whatever order the desktop puts the buttons in (GNOME puts Cancel first).
        assert d._ok.isDefault() and not d._retry.autoDefault()

    def test_wrong_pin_shows_attempts_and_new_pin_must_match(self, qtbot):
        from m365linux.ui.authui import St

        d = self.make(qtbot, FakeAuthRequest(St.CollectPin, pin=self.pin(error="WrongPin", remaining=3)))
        assert "3 attempts" in d._text.text()
        req = FakeAuthRequest(St.CollectPin, pin=self.pin(reason="Set"))
        d = self.make(qtbot, req)
        d._pin.setText("1234")
        d._pin2.setText("9999")
        d._ok.click()
        assert req.calls == [] and "different" in d._text.text()

    def test_touch_failure_retry_and_completion(self, qtbot):
        from m365linux.ui.authui import Fail, St

        req = FakeAuthRequest(St.FinishTokenCollection, failure=Fail.Timeout)
        d = self.make(qtbot, req)
        assert "Touch your security key" in d._text.text()
        req.go(St.RequestFailed)
        assert "did not finish" in d._text.text() and d._retry.isVisibleTo(d)
        d._retry.click()
        req.go(St.Completed)
        assert ("retry",) in req.calls and ("cancel",) not in req.calls

    def test_closing_cancels_once(self, qtbot):
        from m365linux.ui.authui import St

        req = FakeAuthRequest(St.NotStarted)
        d = self.make(qtbot, req)
        d.reject()
        d.reject()
        assert req.calls == [("cancel",)]

    def test_failure_messages(self):
        from m365linux.ui.authui import Fail, failure_message

        assert failure_message(Fail.KeyNotRegistered) == message(MessageKey.KEY_NOT_REGISTERED)
        assert failure_message(Fail.HardPinBlock) == message(MessageKey.PIN_BLOCKED)
        assert "failed" in failure_message(Fail.StorageFull).title

    def test_authui_opens_dialog(self, qtbot):
        from m365linux.ui.authui import AuthUi, SecurityKeyDialog, St

        parent = QWidget()
        qtbot.addWidget(parent)
        AuthUi(parent).handle(1, FakeAuthRequest(St.SelectAccount))
        assert parent.findChildren(SecurityKeyDialog)

    def test_snap_without_security_key_access_says_how_to_turn_it_on(self, qtbot):
        from m365linux.ui.authui import AuthUi, SecurityKeyDialog, St

        parent = QWidget()
        qtbot.addWidget(parent)
        AuthUi(parent, keys_off=lambda: True).handle(1, FakeAuthRequest(St.NotStarted))
        AuthUi(parent).handle(2, FakeAuthRequest(St.NotStarted))
        hinted, plain = (d._text.text() for d in parent.findChildren(SecurityKeyDialog))
        assert hinted.startswith("Allow access to your security keys\n") and "Insert" not in hinted
        assert "Settings › Apps › M365 Linux, turn on “Read/write access to U2F devices exposed”" in hinted
        assert plain == "Insert your security key."


class TestWindowPopupsAndViews:
    def make(self, qtbot, lookup):
        from PySide6.QtGui import QIcon

        from m365linux.ui.window import MainWindow

        cmd, closed = Commands(), []
        w = MainWindow(cmd, lookup, closed.append, QIcon(), animate=False)
        qtbot.addWidget(w)
        return w, cmd, closed

    def test_service_view_popup_and_detach(self, qtbot):
        from PySide6.QtWebEngineCore import QWebEnginePage

        pages = {1: QWebEnginePage(), 2: QWebEnginePage()}
        w, _cmd, closed = self.make(qtbot, pages.get)
        w.show_service(ServiceId.TEAMS, 1)
        assert w.windowTitle() == "Teams" and w.stack.currentWidget() is w._views[ServiceId.TEAMS][1]
        w._views[ServiceId.TEAMS][1].on_download("https://example.com/a.pdf")  # ADR-0018: the view's page
        assert _cmd.calls[-1] == ("download_link", 1, "https://example.com/a.pdf")
        w.show_popup(2, "login.microsoftonline.com")
        assert w._popups[2].windowTitle() == "login.microsoftonline.com — M365 Linux"
        w._popups[2].close()  # user closes the popup → MOD-POLC is told
        assert closed == [2] and 2 not in w._popups
        w.show_popup(2, "login.microsoftonline.com")
        w.detach_page(2)  # engine closes it → no callback
        w.detach_page(1)
        assert closed == [2] and w._views == {} and w.stack.currentWidget() is w.welcome
        for p in pages.values():
            p.deleteLater()

    def test_pages_take_the_window_colour_so_resizing_never_flashes_white(self, qtbot):
        """While a page redraws at its new size (maximise, restore), the engine fills the new area with the page's
        base colour, white by default: a white band flashed on every resize, worst in dark mode (2026-12-10)."""
        from PySide6.QtGui import QColor
        from PySide6.QtWebEngineCore import QWebEnginePage

        from m365linux.ui.theme import DARK, LIGHT

        pages = {1: QWebEnginePage(), 2: QWebEnginePage()}
        w, _, _ = self.make(qtbot, pages.get)
        w.show_service(ServiceId.TEAMS, 1)
        w.show_popup(2, "login.microsoftonline.com")
        assert [p.backgroundColor() for p in pages.values()] == [QColor(LIGHT.window)] * 2
        w.apply_theme(DARK)
        assert [p.backgroundColor() for p in pages.values()] == [QColor(DARK.window)] * 2
        w.detach_page(2)
        w.detach_page(1)
        for p in pages.values():
            p.deleteLater()

    def test_f5_and_reload_button_start_the_shown_app_again(self, qtbot):
        """Teams asks to reconnect after a VPN or network change, and the app had no way to reload (2026-12-02)."""
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWebEngineCore import QWebEnginePage

        page = QWebEnginePage()
        w, cmd, _ = self.make(qtbot, {1: page}.get)
        keys = {s.key().toString() for s in w.findChildren(QShortcut)}
        assert "F5" in keys and "Ctrl+R" not in keys  # Ctrl+R belongs to Outlook (reply), Word and Excel
        f5 = next(s for s in w.findChildren(QShortcut) if s.key() == QKeySequence("F5"))
        f5.activated.emit()  # welcome screen: nothing to reload
        w.show_service(ServiceId.TEAMS, 1)
        f5.activated.emit()
        w._reload_btn.click()
        w.show_offline(ServiceId.OUTLOOK)
        f5.activated.emit()
        retries = [c for c in cmd.calls if c[0] == "retry"]
        assert retries == [("retry", ServiceId.TEAMS), ("retry", ServiceId.TEAMS), ("retry", ServiceId.OUTLOOK)]
        w.detach_page(1)
        page.deleteLater()

    def test_back_button_and_alt_left_step_the_shown_app_back(self, qtbot, monkeypatch):
        """A document opened in Word had no way back to Word's start page (owner 2026-12-15)."""
        from PySide6.QtGui import QKeySequence, QShortcut
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        page = QWebEnginePage()
        w, _cmd, _ = self.make(qtbot, {1: page}.get)
        backs: list[object] = []
        monkeypatch.setattr(QWebEngineView, "back", lambda v: backs.append(v))  # noqa: PLW0108  (needs the view)
        alt_left = next(s for s in w.findChildren(QShortcut) if s.key() == QKeySequence("Alt+Left"))
        alt_left.activated.emit()  # welcome screen: nothing to go back in
        assert backs == [] and w._back_btn.accessibleName()
        w.show_service(ServiceId.WORD, 1)
        w._back_btn.click()
        alt_left.activated.emit()
        assert backs == [w.stack.currentWidget()] * 2
        w.detach_page(1)
        page.deleteLater()

    def test_office_app_shows_a_loading_screen_until_its_file_has_loaded(self, qtbot, monkeypatch):
        """A page showed black while it loaded (owner 2026-12-22): the app's icon is shown meanwhile."""
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        excel, teams = QWebEnginePage(), QWebEnginePage()
        w, _cmd, _ = self.make(qtbot, {1: excel, 2: teams}.get)
        w.show_service(ServiceId.EXCEL, 1)
        view = w._views[ServiceId.EXCEL][1]
        assert w.stack.currentWidget() is view  # nothing loading
        excel.loadStarted.emit()
        assert w.stack.currentWidget() is w.loading and "Excel" in w._loading_text.text()
        backs: list[object] = []
        monkeypatch.setattr(QWebEngineView, "back", lambda v: backs.append(v))  # noqa: PLW0108  (needs the view)
        w._back_btn.click()
        assert backs == [view]  # Back still acts on Excel behind its loading screen
        w.show_service(ServiceId.TEAMS, 2)  # Teams has one too, in its own colour
        teams.loadStarted.emit()
        assert w.stack.currentWidget() is w.loading and "Teams" in w._loading_text.text()
        teams.loadFinished.emit(True)
        assert w.stack.currentWidget() is w._views[ServiceId.TEAMS][1]
        excel.loadFinished.emit(True)  # a background app finishing does not switch the shown one
        assert w.stack.currentWidget() is w._views[ServiceId.TEAMS][1]
        excel.loadStarted.emit()
        w.show_service(ServiceId.EXCEL, 1)
        assert w.stack.currentWidget() is w.loading
        excel.loadFinished.emit(False)  # a failed load shows the page too: never stuck
        assert w.stack.currentWidget() is view
        w.detach_page(1)
        w.detach_page(2)
        excel.deleteLater()
        teams.deleteLater()

    def test_window_commands(self, qtbot, monkeypatch):
        from PySide6.QtWidgets import QApplication

        from m365linux.ui.dialogs import PermissionsDialog

        exits = []
        monkeypatch.setattr(QApplication, "exit", exits.append)
        w, _cmd, _ = self.make(qtbot, lambda p: None)
        w.show()
        w.bring_to_front()
        w.start_hidden()  # no tray under Xvfb → minimised, never lost
        assert w.isMinimized() or not w.isVisible()
        w.open_permissions()
        assert w.findChildren(PermissionsDialog)
        w.set_tab_bar("autohide")
        w.topbar.enterEvent(None) if False else w._cancel_hide()
        w._schedule_hide()
        assert w._hide_timer.isActive()
        w._cancel_hide()
        assert not w._hide_timer.isActive()
        w.quit(3)
        qtbot.waitUntil(lambda: exits == [3], timeout=1000)


class TestMoreDialogs:
    def test_overwrite_defaults_to_cancel(self, dialogs):
        answers = []
        dialogs.confirm_overwrite("/home/u/Downloads/a.pdf", answers.append)
        box = _box(dialogs)
        assert box.defaultButton().text() == "Cancel"
        box.defaultButton().click()
        assert answers == [False]

    def test_crash_report_preview_defaults_to_dont_send(self, dialogs):
        from PySide6.QtWidgets import QPushButton

        answers = []
        dialogs.preview_crash_report("Traceback ...", answers.append)
        d = dialogs._open[-1]
        defaults = [b for b in d.findChildren(QPushButton) if b.isDefault()]
        assert len(defaults) == 1
        default = defaults[0]
        assert default.text() == "Don't send"
        default.click()
        assert answers == [False]


def test_tray_notifier_plain_text_toggle_and_click(qtbot):
    from PySide6.QtWidgets import QSystemTrayIcon

    from m365linux.infra.notify import TrayNotifier, plain

    clicked = []
    n = TrayNotifier(QSystemTrayIcon(), clicked.append)
    assert plain("<b>Hi</b> & \u202e", 100) == "&lt;b&gt;Hi&lt;/b&gt; &amp; "
    n.set_enabled(False)
    assert n.show(ServiceId.TEAMS, "t", "b") is False
    n.set_enabled(True)
    assert n.show(ServiceId.TEAMS, "t", "b") is True  # handled (sound, tray, dock) even with no pop-up server
    n._last = ServiceId.OUTLOOK
    n._clicked()
    assert clicked == [ServiceId.OUTLOOK]


def test_theme_detection_never_raises():
    from m365linux.ui import icons, theme

    assert isinstance(theme.system_is_dark(), bool) and isinstance(theme.animations_enabled(), bool)
    assert theme.tokens(dark=True) is theme.DARK and theme.tokens(dark=False) is theme.LIGHT
    assert theme.tokens() in (theme.LIGHT, theme.DARK)
    assert theme._portal_read("no.such.namespace", "x") is None
    assert not icons.logo_icon().isNull()
    assert not icons.alert_icon(ServiceId.TEAMS).isNull()
    assert icons.alert_icon(ServiceId.TEAMS).cacheKey() != icons.alert_icon(ServiceId.OUTLOOK).cacheKey()


def test_top_edge_hover_reveals_and_leaving_hides(qtbot):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent, QIcon

    from m365linux.ui.window import MainWindow

    w = MainWindow(Commands(), lambda p: None, lambda p: None, QIcon(), animate=False)
    qtbot.addWidget(w)
    w.show()
    w.set_tab_bar("autohide")
    p = QPointF(1, 1)
    w.strip.enterEvent(QEnterEvent(p, p, p))
    qtbot.waitUntil(lambda: w.topbar.maximumHeight() > 0, timeout=1000)
    w.topbar.enterEvent(QEnterEvent(p, p, p))
    assert not w._hide_timer.isActive()
    w.topbar.leaveEvent(QEvent(QEvent.Type.Leave))
    assert w._hide_timer.isActive()


def test_start_detached_runs_a_program(tmp_path):
    from m365linux.main import gui

    assert gui._start_detached("/bin/true", [], str(tmp_path)) is True


def test_unchanged_tabs_are_not_rebuilt(qtbot):
    from PySide6.QtGui import QIcon

    from m365linux.ui.window import MainWindow

    w = MainWindow(Commands(), lambda p: None, lambda p: None, QIcon(), animate=False)
    qtbot.addWidget(w)
    vm = SidebarModel((SidebarItem(ServiceId.TEAMS, "Teams", True, True, False),), signed_in=True)
    w.update_sidebar(vm)
    first = w._buttons[0][1]
    w.update_sidebar(vm)
    assert w._buttons[0][1] is first
