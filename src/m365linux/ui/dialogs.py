"""MOD-DLG — app dialogs (FN-DLG-01…07); implements DialogPort (P-05).

Contract (ports.py): every answer is delivered at most once, on the GUI thread; ``dismiss_all()``
closes dialogs and drops their callbacks. Safe defaults: Deny / Cancel / No are the default and
Escape buttons. All text is plain (``Qt.PlainText``); page content never renders as markup.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import replace
from importlib import resources
from typing import Protocol

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWebEngineCore import QWebEngineDesktopMediaRequest
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from m365linux.domain import catalogue as cat
from m365linux.domain import workspace as ws_domain
from m365linux.domain.msg import message
from m365linux.domain.types import (
    MessageKey,
    OrgHosts,
    Origin,
    PermissionType,
    RememberedPermissions,
    ServiceId,
    Settings,
    UserMessage,
)

_PERM_WORDS = {
    PermissionType.MIC: "your microphone",
    PermissionType.CAMERA: "your camera",
    PermissionType.SCREEN: "your screen",
    PermissionType.NOTIFICATIONS: "desktop notifications",
    PermissionType.CLIPBOARD_RW: "your clipboard",
    PermissionType.IDLE: "whether you are active",
    PermissionType.GEOLOCATION: "your location",
    PermissionType.OTHER: "a device feature",
}


def _once(fn: Callable[..., None]) -> Callable[..., None]:
    done = [False]

    def wrapper(*a: object) -> None:
        if not done[0]:
            done[0] = True
            fn(*a)

    return wrapper


def message_box(parent: QWidget | None, m: UserMessage, icon: QMessageBox.Icon) -> QMessageBox:
    box = QMessageBox(icon, m.title, m.what, QMessageBox.StandardButton.NoButton, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setInformativeText(f"{m.why}\n\n{m.action}")
    box.setWindowModality(Qt.WindowModality.WindowModal)
    return box


class ScreenPicker(QDialog):
    """X11 screen/window picker (FN-DLG, M4). The picker is the consent (D-084): Cancel is the default,
    and the engine request gets exactly one answer: selectScreen / selectWindow / cancel."""

    def __init__(
        self, parent: QWidget | None, req: QWebEngineDesktopMediaRequest, host: str, done: Callable[[bool], None]
    ) -> None:
        super().__init__(parent)
        self._req = req
        self._done = _once(done)
        self._answered = False
        self.setWindowTitle("Share your screen?")
        lay = QVBoxLayout(self)
        lbl = QLabel(f"{host} wants to see your screen. Choose what to share, or Cancel.")
        lbl.setTextFormat(Qt.TextFormat.PlainText)
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self.tabs = QTabWidget()
        self.screens = QListView()
        self.screens.setModel(req.screensModel())
        self.screens.setAccessibleName("Screens")
        self.windows = QListView()
        self.windows.setModel(req.windowsModel())
        self.windows.setAccessibleName("Windows")
        self.tabs.addTab(self.screens, "Entire screen")
        self.tabs.addTab(self.windows, "Window")
        lay.addWidget(self.tabs)
        bb = QDialogButtonBox()
        self.share = bb.addButton("Share", QDialogButtonBox.ButtonRole.AcceptRole)
        cancel = bb.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        self.share.setEnabled(False)
        self.share.clicked.connect(self._share)
        cancel.clicked.connect(self.reject)
        lay.addWidget(bb)
        for v in (self.screens, self.windows):
            v.selectionModel().selectionChanged.connect(self._sync)
        self.tabs.currentChanged.connect(self._sync)
        self.resize(480, 360)

    def _view(self) -> QListView:
        return self.screens if self.tabs.currentIndex() == 0 else self.windows

    def _sync(self, *_a: object) -> None:
        self.share.setEnabled(self._view().currentIndex().isValid() and bool(self._view().selectedIndexes()))

    def _share(self) -> None:
        idx = self._view().currentIndex()
        if self._answered or not idx.isValid():
            return
        self._answered = True
        self._done(True)  # first: Qt asks the follow-up permission inside select*() [Verified]
        if self._view() is self.screens:
            self._req.selectScreen(idx)
        else:
            self._req.selectWindow(idx)
        self.accept()

    def cancel_request(self) -> None:
        if not self._answered:
            self._answered = True
            self._req.cancel()

    def reject(self) -> None:
        if not self._answered:
            self.cancel_request()
            self._done(False)
        super().reject()


class Dialogs:
    def __init__(self, parent: QWidget) -> None:
        self._parent = parent
        self._open: list[QDialog] = []

    def _track(self, d: QDialog) -> None:
        self._open.append(d)
        d.finished.connect(lambda _r, d=d: self._open.remove(d) if d in self._open else None)
        d.open()

    def _question(
        self,
        m: UserMessage,
        yes: str,
        no: str,
        on_answer: Callable[[bool], None],
        icon: QMessageBox.Icon = QMessageBox.Icon.Question,
        extra: QCheckBox | None = None,
    ) -> QMessageBox:
        box = message_box(self._parent, m, icon)
        b_yes = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        b_no = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_no)  # safe default (FR-F7-11)
        box.setEscapeButton(b_no)
        if extra is not None:
            box.setCheckBox(extra)
        cb = _once(on_answer)
        box.finished.connect(lambda _r: cb(box.clickedButton() is b_yes))
        self._track(box)
        return box

    # ------------------------------------------------------------ DialogPort
    def ask_permission(
        self,
        service: ServiceId,
        ptypes: frozenset[PermissionType],
        host: str,
        on_answer: Callable[[bool, bool], None],
    ) -> None:
        name = cat.get_service(service).name
        words = " and ".join(_PERM_WORDS.get(p, "a device feature") for p in sorted(ptypes, key=lambda p: p.value))
        m = UserMessage(
            f"{name} asks for permission",
            f"{name} wants to use {words}.",
            f"The request comes from {host}.",
            "Choose Allow only if you expected this, for example when you join a call.",
        )
        remember = QCheckBox(f"Remember for {name}")
        remember.setVisible(ptypes <= {PermissionType.MIC, PermissionType.CAMERA})
        self._question(m, "Allow", "Deny", lambda ok: on_answer(ok, ok and remember.isChecked()), extra=remember)

    def confirm_download(
        self, name: str, dangerous: bool, default_dir: str, on_answer: Callable[[str | None], None]
    ) -> None:
        cb = _once(on_answer)

        def choose(go: bool) -> None:
            if not go:
                cb(None)
                return
            fd = QFileDialog(self._parent, "Save file", os.path.join(default_dir, name))
            fd.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
            fd.setFileMode(QFileDialog.FileMode.AnyFile)
            fd.setOption(QFileDialog.Option.DontConfirmOverwrite, True)  # the app asks itself (FN-DL-01)
            fd.fileSelected.connect(lambda path: cb(path or None))
            fd.rejected.connect(lambda: cb(None))
            self._track(fd)

        if dangerous:
            self._question(message(MessageKey.DANGEROUS_FILE, name=name), "Save anyway", "Cancel", choose,
                           QMessageBox.Icon.Warning)  # fmt: skip
        else:
            choose(True)

    def confirm_overwrite(self, path: str, on_answer: Callable[[bool], None]) -> None:
        m = UserMessage("Replace file?", f"{os.path.basename(path)} already exists.",
                        "Saving replaces the existing file.", "Choose Replace to overwrite it.")  # fmt: skip
        self._question(m, "Replace", "Cancel", on_answer, QMessageBox.Icon.Warning)

    def confirm_org(self, hosts: OrgHosts, on_answer: Callable[[bool], None]) -> None:
        site = f"{hosts.site_host} and {hosts.my_host}"  # both are trusted from now on
        self._question(message(MessageKey.ORG_CONFIRM, site=site), "Confirm", "Cancel", on_answer)

    def confirm_sign_out(self, on_answer: Callable[[bool], None]) -> None:
        m = UserMessage(
            "Sign out of M365 Linux?",
            "A Microsoft page asked to sign you out.",
            "Signing out ends your session and removes the app's local data, so you can sign in again or with "
            "another account.",
            "Choose Cancel if you did not ask to sign out.",
        )
        self._question(m, "Sign out", "Cancel", on_answer)

    def preview_crash_report(self, text: str, on_answer: Callable[[bool], None]) -> None:
        d = QDialog(self._parent)
        d.setWindowTitle("Send crash report?")
        lay = QVBoxLayout(d)
        lbl = QLabel("The app closed unexpectedly last time. This is everything the report contains:")
        lbl.setTextFormat(Qt.TextFormat.PlainText)
        lbl.setWordWrap(True)
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        bb = QDialogButtonBox()
        send = bb.addButton("Open report page", QDialogButtonBox.ButtonRole.AcceptRole)
        no = bb.addButton("Don't send", QDialogButtonBox.ButtonRole.RejectRole)
        send.setAutoDefault(False)  # Enter must never send (safe default)
        no.setDefault(True)
        send.clicked.connect(d.accept)
        no.clicked.connect(d.reject)
        for w in (lbl, view, bb):
            lay.addWidget(w)
        cb = _once(on_answer)
        d.finished.connect(lambda r: cb(r == QDialog.DialogCode.Accepted.value))
        d.resize(640, 420)
        self._track(d)

    def pick_screen(
        self, page: int, req: QWebEngineDesktopMediaRequest, host: str, done: Callable[[bool], None]
    ) -> None:
        """Direct adapter link from MOD-WEB (``QtEngine.media_picker``)."""
        self._track(ScreenPicker(self._parent, req, host, done))

    def dismiss_all(self) -> None:
        for d in list(self._open):
            if isinstance(d, ScreenPicker):
                d.cancel_request()  # the engine request still needs its one answer
            with contextlib.suppress(RuntimeError, TypeError):
                d.finished.disconnect()  # contract: dismissed dialogs never answer
            d.close()
            d.deleteLater()
        self._open.clear()

    # ------------------------------------------------------------ app messages
    def show_message(self, m: UserMessage) -> None:
        box = message_box(self._parent, m, QMessageBox.Icon.Information)
        box.addButton(QMessageBox.StandardButton.Close)
        self._track(box)


# ---------------------------------------------------------------- shared helpers (window + dialogs)
def label(text: str = "", *, bold: bool = False, wrap: bool = True, role: str | None = None) -> QLabel:
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.TextFormat.PlainText)  # never render page-supplied markup
    lbl.setWordWrap(wrap)
    if role:
        lbl.setProperty("role", role)
    if bold:
        f = lbl.font()
        f.setBold(True)
        lbl.setFont(f)
    return lbl


def primary_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("role", "primary")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


# ---------------------------------------------------------------- permission manager
_PTYPE_NAMES = {PermissionType.MIC: "Microphone", PermissionType.CAMERA: "Camera"}


def origin_string(o: Origin) -> str:
    default = {"https": 443, "http": 80}.get(o.scheme)
    return f"{o.scheme}://{o.host}" + ("" if o.port == default else f":{o.port}")


class PermissionsDialog(QDialog):
    """Permission manager (M4): remembered answers only exist for Teams mic/camera (FN-PERM-02)."""

    def __init__(
        self,
        parent: QWidget,
        remembered: Callable[[], RememberedPermissions],
        revoke: Callable[[str, PermissionType], None],
    ) -> None:
        super().__init__(parent)
        self._remembered = remembered
        self._revoke = revoke
        self.setWindowTitle("Permissions")
        self.setAccessibleName("Remembered permissions")
        self.setMinimumWidth(460)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(20, 20, 20, 20)
        self._lay.addWidget(label("Permissions", role="brand"))
        self._lay.addWidget(
            label("Answers you asked the app to remember. Revoke one to be asked again next time.", role="muted")
        )
        self._rows = QVBoxLayout()
        self._lay.addLayout(self._rows)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        self._lay.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.refresh()

    def refresh(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        entries = sorted(self._remembered().entries, key=lambda e: (e[0].host, e[1].value))
        if not entries:
            self._rows.addWidget(label("Nothing is remembered."))
        for origin, ptype, granted in entries:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            what = f"{_PTYPE_NAMES.get(ptype, ptype.value)} for {origin.host}: {'allowed' if granted else 'blocked'}"
            h.addWidget(label(what), 1)
            b = QPushButton("Revoke")
            b.setAccessibleName(f"Revoke {what}")
            b.clicked.connect(lambda _c=False, o=origin, p=ptype: self._do_revoke(o, p))
            h.addWidget(b)
            self._rows.addWidget(row)

    def _do_revoke(self, o: Origin, p: PermissionType) -> None:
        self._revoke(origin_string(o), p)
        self.refresh()


# ---------------------------------------------------------------- settings (D-086; more in M6)
OPENH264_NOTICE = "OpenH264 Video Codec provided by Cisco Systems, Inc."  # Cisco's wording, where it is turned on


class CodecSwitch(Protocol):
    """Cisco's OpenH264 in the snap (MOD-MAIN gives infra.codec.OpenH264)."""

    def ready(self) -> bool: ...
    def turn_on(self, done: Callable[[bool], None]) -> None: ...
    def turn_off(self) -> None: ...


class SettingsDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        current: Settings,
        on_save: Callable[[Settings], None],
        check_updates: Callable[[Callable[[str | None, bool], None]], None],
        codec: CodecSwitch | None = None,
    ) -> None:
        super().__init__(parent)
        self._current = current
        self._on_save = on_save
        self._check_updates = check_updates
        self._codec = codec
        self.setWindowTitle("Settings")
        self.setAccessibleName("Settings")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 20)
        lay.setSpacing(10)
        lay.addWidget(label("Settings", role="brand"))

        lay.addWidget(label("App tabs", bold=True))
        self.fixed = QRadioButton("Always show the tab bar")
        self.autohide = QRadioButton("Hide the tab bar until I point at the top edge or press F10")
        (self.autohide if current.tab_bar == "autohide" else self.fixed).setChecked(True)
        lay.addWidget(self.fixed)
        lay.addWidget(self.autohide)
        grid = QGridLayout()
        self.visible: dict[ServiceId, QCheckBox] = {}
        for i, s in enumerate(ServiceId):
            cb = QCheckBox(cat.get_service(s).name)
            cb.setChecked(s in current.visible)
            self.visible[s] = cb
            grid.addWidget(cb, i // 4, i % 4)
        lay.addLayout(grid)

        lay.addWidget(label("Behaviour", bold=True))
        self.office_in_app = QCheckBox("Open Word, Excel and PowerPoint links inside the app")
        self.notifications = QCheckBox("Show desktop notifications for Teams and Outlook")
        self.autostart = QCheckBox("Start with my desktop")
        self.start_minimised = QCheckBox("Start in the tray")
        self.updates = QCheckBox("Check once a day for a new version")
        for cb, on in ((self.office_in_app, current.office_in_app), (self.notifications, current.notifications),
                       (self.autostart, current.autostart), (self.start_minimised, current.start_minimised),
                       (self.updates, bool(current.update_opt_in))):  # fmt: skip
            cb.setChecked(on)
            lay.addWidget(cb)
        row = QHBoxLayout()
        self.check = QPushButton("Check for updates")
        self.check.clicked.connect(self._check)
        self.check_result = label("", wrap=False)
        row.addWidget(self.check)
        row.addWidget(self.check_result)
        row.addStretch(1)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(label("Free memory of unused Office apps after", wrap=False))
        self.suspend = QSpinBox()
        self.suspend.setRange(ws_domain.MIN_DELAY_S // 60, ws_domain.MAX_DELAY_S // 60)
        self.suspend.setSuffix(" min")
        self.suspend.setValue(current.suspend_delay_s // 60)
        self.suspend.setAccessibleName("Minutes before unused Office apps are suspended")
        row.addWidget(self.suspend)
        row.addStretch(1)
        lay.addLayout(row)

        if codec is not None:  # the snap only: its engine needs Cisco's codec to share a screen (ADR-0020)
            lay.addWidget(label("Screen sharing", bold=True))
            row = QHBoxLayout()
            row.addWidget(label(OPENH264_NOTICE, wrap=False))
            terms = QPushButton("License")
            terms.setFlat(True)
            terms.clicked.connect(self._show_codec_license)
            row.addWidget(terms)
            row.addStretch(1)
            lay.addLayout(row)
            row = QHBoxLayout()
            self.codec_button = QPushButton()
            self.codec_button.clicked.connect(self._toggle_codec)
            self.codec_result = label("", wrap=False)
            row.addWidget(self.codec_button)
            row.addWidget(self.codec_result)
            row.addStretch(1)
            lay.addLayout(row)
            self._show_codec(codec.ready(), "" if codec.ready() else "Teams needs it to share your screen.")

        bb = QDialogButtonBox()
        save = bb.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setProperty("role", "primary")
        cancel = bb.addButton(QDialogButtonBox.StandardButton.Cancel)
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)
        lay.addWidget(bb)

    def result_settings(self) -> Settings:
        return replace(
            self._current,
            visible=frozenset(s for s, cb in self.visible.items() if cb.isChecked()),
            office_in_app=self.office_in_app.isChecked(),
            notifications=self.notifications.isChecked(),
            autostart=self.autostart.isChecked(),
            start_minimised=self.start_minimised.isChecked(),
            update_opt_in=self.updates.isChecked(),
            suspend_delay_s=self.suspend.value() * 60,
            tab_bar="autohide" if self.autohide.isChecked() else "fixed",
        )

    def _save(self) -> None:
        self._on_save(self.result_settings())
        self.accept()

    def _check(self) -> None:
        self.check.setEnabled(False)
        self.check_result.setText("Checking…")
        self._check_updates(self._checked)

    def _show_codec(self, on: bool, text: str) -> None:
        self.codec_button.setEnabled(True)
        self.codec_button.setText("Turn off" if on else "Turn on")
        self.codec_result.setText(text)

    def _toggle_codec(self) -> None:
        if self._codec is None:
            return
        if self._codec.ready():
            self._codec.turn_off()
            self._show_codec(False, "Restart the app to stop using it.")
            return
        self.codec_button.setEnabled(False)
        self.codec_result.setText("Downloading…")
        self._codec.turn_on(self._codec_done)

    def _codec_done(self, ok: bool) -> None:
        if shiboken6.isValid(self.codec_result):  # the dialog may have closed meanwhile
            done = "Restart the app to share your screen." if ok else "Couldn't download. Try again later."
            self._show_codec(ok, done)

    def _show_codec_license(self) -> None:
        d = QDialog(self)
        d.setWindowTitle("OpenH264 license")
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.resize(640, 480)
        lay = QVBoxLayout(d)
        terms = resources.files("m365linux.ui").joinpath("assets/openh264-license.txt").read_text("utf-8")
        text = QPlainTextEdit(terms)
        text.setReadOnly(True)
        lay.addWidget(text)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.open()

    def _checked(self, newer: str | None, ok: bool) -> None:
        if not shiboken6.isValid(self.check_result):
            return  # the dialog closed while the check ran
        self.check.setEnabled(True)
        self.check_result.setText(
            f"Version {newer} is available." if newer else "You're up to date." if ok else
            "Couldn't check. Try again later."
        )  # fmt: skip
