"""MOD-UI — shell UI (FN-UI-01…06); implements ViewPort (P-04). Redesigned per D-086.

Frameless main window: the top tab bar (fixed, or auto-hide: hover the top edge or press F10) is the top of the
window and carries its own minimise/maximise/close controls; its empty space moves the window and a thin edge
resizes it, both through the window manager. Fluent-style flat theme from ``theme.py``, own icons.
No address bar or forward; a Back button steps the shown app back. The window only shows pages the core created.
Popups stay hidden until MOD-POLC says a sign-in page committed and show their host in the title.
Keyboard: Ctrl+1…7 switch apps, Alt+Left back, F5 reload, Ctrl+, settings, Ctrl+Q quit.
Every control has an accessible name.
"""

from __future__ import annotations

import functools
import html
import logging
from collections.abc import Callable
from typing import ClassVar

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QContextMenuEvent,
    QEnterEvent,
    QHideEvent,
    QIcon,
    QKeySequence,
    QMouseEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from m365linux.app.ports import UserCommandPort
from m365linux.app.types import PageId, SidebarModel
from m365linux.domain import catalogue as cat
from m365linux.domain import workspace as ws_domain
from m365linux.domain.msg import message
from m365linux.domain.types import (
    MessageKey,
    RememberedPermissions,
    ServiceId,
    Settings,
    UserMessage,
)
from m365linux.ui import icons
from m365linux.ui.dialogs import CodecSwitch, PermissionsDialog, SettingsDialog, label, primary_button
from m365linux.ui.theme import ANIM_MS, LIGHT, Tokens, palette, stylesheet

log = logging.getLogger(__name__)

APP_NAME = "M365 Linux"
DISCLAIMER = (
    "Unofficial app, not affiliated with Microsoft. Microsoft 365, Teams, Outlook, Word, Excel, PowerPoint, "
    "OneDrive and SharePoint are trademarks of the Microsoft group of companies."
)
HIDE_DELAY_MS = 700
RESIZE_BORDER = 4  # px: the window has no system frame, so this edge resizes it (none when maximised)
TAB_ICON = 20  # px; Fluent 2 icon size, as in the Teams app bar
LOADING_ICON = 48  # px; the app's icon on the screen shown while its page loads
# A page stays empty (black in the dark theme) until the app draws its own start screen (owner 2026-12-22). Each app's
# own colour, at least 3:1 against both themes' background; Microsoft's logos are not used. Only real page loads show
# it: Teams' and Outlook's in-page moves (history, #) emit no loadStarted [Verified 2026-12-22].
LOADING_APPS = {
    ServiceId.TEAMS: "#5B5FC7", ServiceId.OUTLOOK: "#0F6CBD", ServiceId.WORD: "#2B7CD3", ServiceId.EXCEL: "#107C41",
    ServiceId.POWERPOINT: "#C43E1C", ServiceId.ONEDRIVE: "#0F78D4", ServiceId.SHAREPOINT: "#038387",
}


class WebView(QWebEngineView):
    """No page tooltips (an element's ``title``): a Teams link preview's text covered the reaction bar,
    and the owner found them noise. Teams and Outlook draw their own button tooltips inside the page,
    which are not affected. (Handled here, not by an event filter: D-090.)"""

    on_download: Callable[[str], None] | None = None  # the right-click Download (ADR-0018), set by the window

    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.Type.ToolTip:
            QToolTip.hideText()
            return True
        return super().event(e)

    def contextMenuEvent(self, e: QContextMenuEvent) -> None:
        menu = self.createStandardContextMenu()
        req = self.lastContextMenuRequest()
        save = self.pageAction(QWebEnginePage.WebAction.DownloadLinkToDisk)
        if self.on_download is not None and req is not None and req.linkUrl().isValid() and save in menu.actions():
            link_menu(menu, save, req.linkUrl().toString(QUrl.ComponentFormattingOption.FullyEncoded), self.on_download)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(e.globalPos())


def link_menu(menu: QMenu, save: QAction, link: str, download: Callable[[str], None]) -> None:
    """ADR-0018: "Download" heads the menu on a link, in place of Qt's "Save link", which saves SharePoint's web page
    (or its sign-in page) instead of the file."""
    act = QAction("Download", menu)
    act.triggered.connect(lambda: download(link))
    first = menu.actions()[0]  # the menu holds at least "Save link"
    menu.insertAction(first, act)
    menu.insertSeparator(first)
    menu.removeAction(save)


# ---------------------------------------------------------------- message bar
class MessageBar(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("MessageBar")
        self.setAccessibleName("Message")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 12, 8)
        self._title = label(bold=True, wrap=False)
        self._text = label()
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # commands to copy
        self._action = QPushButton()
        close = QPushButton("Dismiss")
        close.setAccessibleName("Dismiss message")
        close.clicked.connect(self.hide)
        lay.addWidget(self._title)
        lay.addWidget(self._text, 1)
        lay.addWidget(self._action)
        lay.addWidget(close)
        self._fn: Callable[[], None] | None = None
        self._action.clicked.connect(self._run)
        self.hide()

    def show_message(self, m: UserMessage, action: Callable[[], None] | None, label: str = "Try again") -> None:
        self._title.setText(m.title)
        self._text.setText(f"{m.what} {m.why} {m.action}")
        self._fn = action
        self._action.setText(label)
        self._action.setVisible(action is not None)
        self.show()

    def _run(self) -> None:
        fn, self._fn = self._fn, None
        self.hide()
        if fn is not None:
            fn()


# ---------------------------------------------------------------- popup windows
class PopupWindow(QWidget):
    """A sign-in popup: shown only after a sign-in page committed; host in the title (FR-F7-12)."""

    def __init__(self, page: QWebEnginePage, host: str, on_closed: Callable[[], None], style: str = "") -> None:
        super().__init__(None, Qt.WindowType.Window)
        self._on_closed = on_closed
        self._closing_by_app = False
        self.setWindowTitle(f"{host} — {APP_NAME}")
        self.setAccessibleName(f"Window for {host}")
        self.setStyleSheet(style)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = label(f"Page from {host}", wrap=False, role="muted")
        bar.setContentsMargins(12, 6, 12, 6)
        lay.addWidget(bar)
        self.view = WebView(self)
        self.view.setPage(page)
        lay.addWidget(self.view)
        self.resize(520, 680)

    def close_by_app(self) -> None:
        self._closing_by_app = True
        self.close()

    def closeEvent(self, e: QCloseEvent) -> None:
        if not self._closing_by_app:
            self._on_closed()
        super().closeEvent(e)


# ---------------------------------------------------------------- top bar
class RevealStrip(QWidget):
    """Thin strip at the top edge in auto-hide mode: pointing at it reveals the tab bar."""

    def __init__(self, on_enter: Callable[[], None]) -> None:
        super().__init__()
        self.setObjectName("RevealStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(5)
        self.setAccessibleName("Show app tabs")
        self.setToolTip("Show app tabs")  # shortcuts are listed in the README, not on hover (owner, 2026-12-21)
        self._on_enter = on_enter

    def enterEvent(self, e: QEnterEvent) -> None:
        self._on_enter()
        super().enterEvent(e)


class TopBar(QFrame):
    def __init__(self, on_enter: Callable[[], None], on_leave: Callable[[], None]) -> None:
        super().__init__()
        self.setObjectName("TopBar")
        self.setAccessibleName("App tabs")
        self._on_enter = on_enter
        self._on_leave = on_leave
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(12, 0, 8, 0)
        self.lay.setSpacing(4)
        self.logo = QLabel()
        self.logo.setFixedSize(24, 24)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setAccessibleName(APP_NAME)
        self.lay.addWidget(self.logo)
        self.lay.addSpacing(12)
        self.tabs = QHBoxLayout()
        self.tabs.setSpacing(2)
        self.lay.addLayout(self.tabs)
        self.lay.addStretch(1)

    def enterEvent(self, e: QEnterEvent) -> None:
        self._on_enter()
        super().enterEvent(e)

    def leaveEvent(self, e: QEvent) -> None:
        self._on_leave()
        super().leaveEvent(e)

    # No system title bar: the bar's empty space (logo, gaps) moves the window, like a title bar. The window
    # manager does the move, so snapping and Wayland work; tab and icon buttons keep their clicks.
    def mousePressEvent(self, e: QMouseEvent) -> None:
        handle = self.window().windowHandle()
        if e.button() is Qt.MouseButton.LeftButton and handle is not None and handle.startSystemMove():
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:
        if e.button() is Qt.MouseButton.LeftButton:
            _toggle_maximized(self.window())
            e.accept()
            return
        super().mouseDoubleClickEvent(e)


def _toggle_maximized(w: QWidget) -> None:
    if w.isMaximized():
        w.showNormal()
    else:
        w.showMaximized()


class ResizeFrame(QWidget):
    """The window's root: its thin border resizes the frameless window through the window manager."""

    _CURSORS: ClassVar[dict[Qt.Edge, Qt.CursorShape]] = {
        Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor,
        Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
        Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor,
        Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
        Qt.Edge.LeftEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
        Qt.Edge.RightEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
        Qt.Edge.RightEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
        Qt.Edge.LeftEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("ResizeFrame")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMouseTracking(True)

    def edges_at(self, x: int, y: int) -> Qt.Edge:
        lay = self.layout()
        m = lay.contentsMargins().left() if lay is not None else 0  # 0 when maximised: no resize edge
        e = Qt.Edge(0)
        if m:
            if x < m:
                e |= Qt.Edge.LeftEdge
            elif x >= self.width() - m:
                e |= Qt.Edge.RightEdge
            if y < m:
                e |= Qt.Edge.TopEdge
            elif y >= self.height() - m:
                e |= Qt.Edge.BottomEdge
        return e

    def mouseMoveEvent(self, e: QMouseEvent) -> None:
        cursor = self._CURSORS.get(self.edges_at(int(e.position().x()), int(e.position().y())))
        if cursor is None:
            self.unsetCursor()
        else:
            self.setCursor(cursor)
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        edges = self.edges_at(int(e.position().x()), int(e.position().y()))
        handle = self.window().windowHandle()
        if e.button() is Qt.MouseButton.LeftButton and edges != Qt.Edge(0) and handle is not None:
            handle.startSystemResize(edges)
            e.accept()
            return
        super().mousePressEvent(e)

    def leaveEvent(self, e: QEvent) -> None:
        self.unsetCursor()
        super().leaveEvent(e)


def _icon_button(name: str, accessible: str, tip: str) -> QToolButton:
    b = QToolButton()
    b.setObjectName("IconButton")
    b.setAccessibleName(accessible)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setProperty("icon_name", name)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click shows no focus ring; the Tab key still does
    return b


# ---------------------------------------------------------------- main window
class MainWindow(QMainWindow):
    def __init__(
        self,
        commands: UserCommandPort,
        page_lookup: Callable[[PageId], QWebEnginePage | None],
        on_popup_closed: Callable[[PageId], None],
        icon: QIcon,
        remembered: Callable[[], RememberedPermissions] = RememberedPermissions,
        settings: Callable[[], Settings] = Settings,
        tokens: Tokens = LIGHT,
        animate: bool = True,
    ) -> None:
        super().__init__()
        self._cmd = commands
        self._lookup = page_lookup
        self._on_popup_closed = on_popup_closed
        self._remembered = remembered
        self._settings = settings
        self._animate = animate
        self._views: dict[ServiceId, tuple[PageId, QWebEngineView]] = {}
        self._popups: dict[PageId, PopupWindow] = {}
        self._quitting = False
        self._autohide = False
        self._vm: SidebarModel | None = None
        self.on_scale_changed: Callable[[], None] | None = None  # set by MOD-MAIN on X11 only
        self.codec: CodecSwitch | None = None  # set by MOD-MAIN in the snap only
        self._start_dpr = self.devicePixelRatioF()
        self.setWindowTitle(APP_NAME)  # not shown on screen, but used by the task switcher and screen readers
        self.setWindowIcon(icon)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)  # the purple tab bar is the top of the window
        self.setObjectName("MainWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)  # the resize ring is invisible, not a border
        self.resize(1280, 820)

        root = self.frame = ResizeFrame()
        self._outer = QVBoxLayout(root)
        self._outer.setContentsMargins(RESIZE_BORDER, RESIZE_BORDER, RESIZE_BORDER, RESIZE_BORDER)
        # The content has its own cursor: otherwise it inherits the frame's resize arrow, which stays set when
        # the pointer moves inward from the edge (the frame gets no further mouse events there).
        content = QWidget()
        content.setObjectName("Content")
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        content.setCursor(Qt.CursorShape.ArrowCursor)
        self._outer.addWidget(content)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.strip = RevealStrip(self.reveal_tabs)
        self.strip.hide()
        outer.addWidget(self.strip)
        self.topbar = TopBar(self._cancel_hide, self._schedule_hide)
        outer.addWidget(self.topbar)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[tuple[ServiceId, QToolButton]] = []
        self._back_btn = _icon_button("back", "Go back in the current app", "Back")
        self._reload_btn = _icon_button("reload", "Reload the current app", "Reload")
        self._perms = _icon_button("shield", "Manage remembered permissions", "Permissions")
        self._settings_btn = _icon_button("sliders", "Open settings", "Settings")
        self._signout = _icon_button("logout", "Sign out and delete local data", "Sign out")
        self._reload_btn.clicked.connect(self._reload)
        self._back_btn.clicked.connect(self._back)
        self._perms.clicked.connect(self.open_permissions)
        self._settings_btn.clicked.connect(self.open_settings)
        self._signout.clicked.connect(self._cmd.sign_out)
        self._signout.setEnabled(False)
        for b in (self._back_btn, self._reload_btn, self._perms, self._settings_btn, self._signout):
            self.topbar.lay.addWidget(b)
        self._min = _icon_button("minimize", "Minimise window", "Minimise")
        self._max = _icon_button("maximize", "Maximise window", "Maximise")
        self._close = _icon_button("close", "Close window (keeps running in the tray)", "Close")
        self._min.clicked.connect(self.showMinimized)
        self._max.clicked.connect(lambda: _toggle_maximized(self))
        self._close.clicked.connect(self.close)
        self.topbar.lay.addSpacing(12)
        for b in (self._min, self._max, self._close):
            self.topbar.lay.addWidget(b)
        self.bar = MessageBar()
        outer.addWidget(self.bar)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.welcome = self._make_welcome()
        self.offline, self._offline_text, self._offline_retry = self._make_offline()
        self._offline_service: ServiceId | None = None
        self._offline_retry.clicked.connect(self._retry_offline)
        self.loading, self._loading_icon, self._loading_text = self._make_loading()
        self._current: ServiceId | None = None  # the service whose page (or loading screen) is shown
        self._busy: set[ServiceId] = set()  # LOADING_APPS pages between loadStarted and loadFinished
        self.stack.addWidget(self.welcome)
        self.stack.addWidget(self.offline)
        self.stack.addWidget(self.loading)
        self.setCentralWidget(root)

        self._anim = QPropertyAnimation(self.topbar, b"maximumHeight", self)
        self._anim.setDuration(ANIM_MS if animate else 0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(HIDE_DELAY_MS)
        self._hide_timer.timeout.connect(self._collapse_if_idle)

        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        for text, fn in (("Show", self._cmd.show_window), ("Sign out", self._cmd.sign_out), ("Quit", self._cmd.quit)):
            act = QAction(text, menu)
            act.triggered.connect(fn)
            menu.addAction(act)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(lambda reason: self._cmd.show_window())
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self._mail = False  # mail arrived since the user last had the window in front
        self._unread = 0  # Teams' unread number

        QShortcut(QKeySequence("Ctrl+Q"), self, self._cmd.quit)
        QShortcut(QKeySequence("Ctrl+,"), self, self.open_settings)
        # F5 only: Ctrl+R is Reply in Outlook, align right in Word and fill right in Excel.
        QShortcut(QKeySequence("F5"), self, self._reload)
        QShortcut(QKeySequence("Alt+Left"), self, self._back)
        for i in range(1, 8):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, lambda i=i: self._select_nth(i - 1))
        # F10, not Alt: catching a bare Alt needs an app-wide Python event filter, which crashes
        # PySide6 6.12 as soon as a web view appears [Verified 2026-11-28, D-090].
        QShortcut(QKeySequence("F10"), self, self._reveal_briefly, context=Qt.ShortcutContext.ApplicationShortcut)
        self.apply_theme(tokens)

    # ------------------------------------------------------------ building blocks
    def _card(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.addStretch(1)
        card = QFrame()
        card.setObjectName("Card")
        card.setMaximumWidth(560)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(40, 36, 40, 36)
        lay.setSpacing(12)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(card, 4)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)
        return page, lay

    def _make_loading(self) -> tuple[QWidget, QLabel, QLabel]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(16)
        lay.addStretch(1)
        icon = QLabel()
        icon.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        text = label("", role="muted")
        text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(icon)
        lay.addWidget(text)
        lay.addStretch(2)
        return page, icon, text

    def _make_welcome(self) -> QWidget:
        page, lay = self._card()
        self._welcome_logo = QLabel()
        self._welcome_logo.setPixmap(icons.logo_pixmap(112, self.devicePixelRatioF()))
        self._welcome_logo.setAccessibleName(f"{APP_NAME} logo")
        lay.addWidget(self._welcome_logo, 0, Qt.AlignmentFlag.AlignHCenter)
        title = label(APP_NAME, role="title")
        title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(title)
        lbl = label("Teams, Outlook and Office in one window.", role="muted")
        lbl.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(lbl)
        btn = primary_button("Sign in")
        btn.setAccessibleName("Sign in with your work or school account")
        btn.setMinimumWidth(180)
        btn.clicked.connect(self._cmd.sign_in)
        lay.addSpacing(8)
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(8)
        note = label(DISCLAIMER, role="muted")
        note.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        f = note.font()
        f.setPointSizeF(max(8.0, f.pointSizeF() * 0.85))
        note.setFont(f)
        lay.addWidget(note)
        return page

    def _make_offline(self) -> tuple[QWidget, QLabel, QPushButton]:
        page, lay = self._card()
        self._offline_icon = QLabel()
        lay.addWidget(self._offline_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        text = label()
        text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(text)
        retry = primary_button("Try again")
        lay.addWidget(retry, 0, Qt.AlignmentFlag.AlignHCenter)
        return page, text, retry

    # ------------------------------------------------------------ theme
    def apply_theme(self, t: Tokens) -> None:
        self._tokens = t
        QApplication.setPalette(palette(t))  # app-wide: dialogs are separate windows and don't inherit
        self.setPalette(palette(t))
        self.setStyleSheet(stylesheet(t))
        self.topbar.logo.setPixmap(icons.logo_pixmap(24, self.devicePixelRatioF()))
        plate = f"background: {t.logo_plate}; border-radius: %dpx; padding: %dpx;"
        self._welcome_logo.setStyleSheet(plate % (28, 12))  # Qt ignores a radius over half the size
        for b in (self._back_btn, self._reload_btn, self._perms, self._settings_btn, self._signout, self._min,
                  self._max, self._close):
            b.setIcon(icons.icon(str(b.property("icon_name")), t.bar_text))
        self._offline_icon.setPixmap(icons.icon("offline", t.muted, size=48).pixmap(48, 48))
        for popup in self._popups.values():
            popup.setPalette(palette(t))
            popup.setStyleSheet(stylesheet(t))
        for view in [v for _, v in self._views.values()] + [p.view for p in self._popups.values()]:
            self._colour_page(view.page())
        if self._vm is not None:
            vm, self._vm = self._vm, None  # force the rebuild with the new colours
            self.update_sidebar(vm)

    # ------------------------------------------------------------ tab bar mode (D-086)
    def set_tab_bar(self, mode: str) -> None:
        self._autohide = mode == "autohide"
        self.strip.setVisible(self._autohide)
        self._anim.stop()
        if self._autohide:
            self.topbar.setMaximumHeight(0)
        else:
            self.topbar.setMaximumHeight(16777215)

    def reveal_tabs(self) -> None:
        if not self._autohide:
            return
        self._hide_timer.stop()
        self._animate_to(self.topbar.sizeHint().height())

    def _schedule_hide(self) -> None:
        if self._autohide:
            self._hide_timer.start()

    def _cancel_hide(self) -> None:
        self._hide_timer.stop()

    def _collapse_if_idle(self) -> None:
        if self._autohide and not self.topbar.underMouse() and not self.strip.underMouse():
            self._animate_to(0)

    def _animate_to(self, h: int) -> None:
        self._anim.stop()
        self._anim.setStartValue(self.topbar.maximumHeight() if self.topbar.maximumHeight() < 10000 else h)
        self._anim.setEndValue(h)
        self._anim.start()

    def _reveal_briefly(self) -> None:
        if self._autohide:
            self.reveal_tabs()
            self._hide_timer.start(2000)

    # ------------------------------------------------------------ ViewPort
    def show_service(self, s: ServiceId, page: PageId) -> None:
        qpage = self._lookup(page)
        if qpage is None:
            return
        held = self._views.get(s)
        if held is None or held[0] != page:
            if held is not None:
                self._drop_view(s)
            view = WebView(self.stack)
            view.on_download = functools.partial(self._cmd.download_link, page)
            view.setPage(qpage)
            self._colour_page(qpage)
            view.setAccessibleName(cat.get_service(s).name)
            self.stack.addWidget(view)
            self._views[s] = (page, view)
            if s in LOADING_APPS:
                qpage.loadStarted.connect(lambda s=s: self._set_busy(s, True))
                qpage.loadFinished.connect(lambda _ok, s=s: self._set_busy(s, False))  # failed too: never stuck
                if qpage.isLoading():
                    self._busy.add(s)
        self._current = s
        self._show_current()
        self.setWindowTitle(cat.get_service(s).name)  # just "Teams": the app name only adds noise
        for svc, b in self._buttons:
            if svc is s:
                b.setChecked(True)

    def _set_busy(self, s: ServiceId, busy: bool) -> None:
        (self._busy.add if busy else self._busy.discard)(s)
        if s is self._current:
            self._show_current()

    def _show_current(self) -> None:
        """The current service's page, or its loading screen while Word, Excel or PowerPoint loads a file."""
        held = self._views.get(self._current) if self._current is not None else None
        if held is None or self._current is None:
            return
        if self._current not in self._busy:
            self.stack.setCurrentWidget(held[1])
            return
        name = cat.get_service(self._current).name
        glyph = icons.SERVICE_ICON[self._current]
        pm = icons.pixmap(glyph, LOADING_APPS[self._current], LOADING_ICON, self.devicePixelRatioF())
        self._loading_icon.setPixmap(pm)
        self._loading_text.setText(f"Opening {name}…")
        self.loading.setAccessibleName(f"Opening {name}")
        self.stack.setCurrentWidget(self.loading)

    def show_welcome(self) -> None:
        self._current = None
        self.stack.setCurrentWidget(self.welcome)
        self.setWindowTitle(APP_NAME)

    def show_offline(self, s: ServiceId) -> None:
        m = message(MessageKey.OFFLINE, service=cat.get_service(s).name)
        self._offline_text.setText(f"{m.what}\n{m.why}\n{m.action}")
        self._offline_service = s
        self._current = None
        self.stack.setCurrentWidget(self.offline)

    def show_message(self, m: UserMessage, action: Callable[[], None] | None = None) -> None:
        self.bar.show_message(m, action)
        if not self.isVisible() and self.tray.isVisible():
            # Message parameters can come from web content (file or host names): plain text only.
            self.tray.showMessage(html.escape(m.title[:120]), html.escape(m.what[:400]))

    def update_sidebar(self, vm: SidebarModel) -> None:
        """The app tabs (the port keeps its historical name)."""
        if vm == self._vm and self._buttons:
            return  # called on every load/commit; rebuilding unchanged tabs only cost time and flicker
        self._vm = vm
        t = self._tokens
        for _, b in self._buttons:
            self._group.removeButton(b)
            b.deleteLater()
        self._buttons = []
        for i, item in enumerate(vm.items):
            b = QToolButton()
            b.setObjectName("Tab")
            b.setText(item.name)
            name = "offline" if item.offline else icons.SERVICE_ICON.get(item.service, "doc")
            b.setIcon(icons.icon(name, t.bar_muted, t.bar_text, size=TAB_ICON))
            b.setIconSize(QSize(TAB_ICON, TAB_ICON))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setChecked(item.active)
            b.setEnabled(item.enabled)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click shows no focus ring; the Tab key still does
            b.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            state = ", offline" if item.offline else "" if item.enabled else ", needs your organisation first"
            b.setAccessibleName(f"{item.name}{state} (Ctrl+{i + 1})")
            b.setToolTip(f"{item.name}{state}" if state else "")  # the name is on the tab; shortcuts in the README
            b.clicked.connect(lambda _c=False, s=item.service: self._cmd.select_service(s))
            self._group.addButton(b)
            self.topbar.tabs.addWidget(b)
            self._buttons.append((item.service, b))
        self._signout.setEnabled(vm.signed_in)

    def show_popup(self, page: PageId, host: str) -> None:
        qpage = self._lookup(page)
        if qpage is None or page in self._popups:
            return
        w = PopupWindow(qpage, host, lambda: self._popup_closed_by_user(page), stylesheet(self._tokens))
        self._colour_page(qpage)
        self._popups[page] = w
        w.show()
        w.raise_()

    def bring_to_front(self) -> None:
        # Un-minimise without showNormal(): that would also drop "maximised" (tray Show, second launch, links).
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def start_hidden(self) -> None:
        if self.tray.isVisible():
            self.hide()
        else:
            self.showMinimized()

    def quit(self, code: int) -> None:
        self._quitting = True
        QTimer.singleShot(0, lambda: QApplication.exit(code))

    # ------------------------------------------------------------ dialogs
    def open_permissions(self) -> None:
        d = PermissionsDialog(self, self._remembered, self._cmd.revoke_permission)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.open()

    def open_settings(self) -> None:
        def save(new: Settings) -> None:
            self._cmd.apply_settings(ws_domain.settings_to_raw(new))
            self.set_tab_bar(new.tab_bar)

        d = SettingsDialog(self, self._settings(), save, self._cmd.check_updates, self.codec)
        d.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        d.open()

    # ------------------------------------------------------------ engine → UI (direct link)
    def detach_page(self, page: PageId) -> None:
        """Called by MOD-WEB before a page is deleted: no view may keep it."""
        for s, (pid, _) in list(self._views.items()):
            if pid == page:
                self._drop_view(s)
        popup = self._popups.pop(page, None)
        if popup is not None:
            popup.view.setPage(None)  # type: ignore[arg-type]
            popup.close_by_app()
            popup.deleteLater()

    def _drop_view(self, s: ServiceId) -> None:
        held = self._views.pop(s, None)
        if held is None:
            return
        self._busy.discard(s)
        view = held[1]
        if self.stack.currentWidget() in (view, self.loading) and self._current is s:
            self._current = None
            self.stack.setCurrentWidget(self.welcome)
        self.stack.removeWidget(view)
        view.setPage(None)  # type: ignore[arg-type]
        view.deleteLater()

    def _colour_page(self, page: QWebEnginePage) -> None:
        # While a page redraws at a new size (maximise, restore) the engine fills the new area with this colour;
        # Chromium's default is white, which flashed as a band across the window, worst in dark mode.
        page.setBackgroundColor(QColor(self._tokens.window))

    def _popup_closed_by_user(self, page: PageId) -> None:
        if self._popups.pop(page, None) is not None:
            self._on_popup_closed(page)

    # ------------------------------------------------------------ internals
    def _select_nth(self, n: int) -> None:
        if 0 <= n < len(self._buttons):
            self._cmd.select_service(self._buttons[n][0])

    def _retry_offline(self) -> None:
        if self._offline_service is not None:
            self._cmd.retry(self._offline_service)

    def _shown_widget(self) -> QWidget | None:
        """The shown page; on the loading screen, the page it stands in for (Back and F5 still act on it)."""
        shown = self.stack.currentWidget()
        if shown is self.loading and self._current in self._views:
            return self._views[self._current][1]
        return shown

    def _back(self) -> None:
        """One step back in the shown app, as a browser's Back would: from a document opened in Word back to Word's
        start page (owner 2026-12-15). The step is an ordinary navigation, so MOD-POLC still decides it."""
        current = self._shown_widget()
        for _, view in self._views.values():
            if view is current:
                view.back()

    def _reload(self) -> None:
        """Start the shown app again, as a browser's F5 would. Teams asks for this when it loses its connection
        (a VPN or network change); a fresh start also signs in again when the session has ended."""
        current = self._shown_widget()
        if current is self.offline:
            self._retry_offline()
        for s, (_, view) in self._views.items():
            if view is current:
                self._cmd.retry(s)

    def event(self, e: QEvent) -> bool:
        if e.type() == QEvent.Type.DevicePixelRatioChange and self.on_scale_changed is not None:
            if self.devicePixelRatioF() != self._start_dpr:
                self.on_scale_changed()
        return super().event(e)

    def attention(self, service: ServiceId) -> None:
        """A notification: new mail marks the tray icon until the window is activated."""
        if service is ServiceId.OUTLOOK and not self.isActiveWindow():
            self._mail = True
            self._update_tray()

    def set_unread(self, count: int) -> None:
        if count != self._unread:
            self._unread = count
            self._update_tray()

    def _update_tray(self) -> None:
        """Owner's rule (2026-12-24): the tray never blinks, and shows mail and Teams' number only while the window
        is closed; minimised or behind others, the dock icon does."""
        closed = not self.isVisible()
        self.tray.setIcon(icons.tray_icon(self._mail, self._unread) if closed else self.windowIcon())

    def showEvent(self, e: QShowEvent) -> None:
        super().showEvent(e)
        self._update_tray()

    def hideEvent(self, e: QHideEvent) -> None:
        super().hideEvent(e)
        self._update_tray()

    def changeEvent(self, e: QEvent) -> None:
        if e.type() is QEvent.Type.ActivationChange and self.isActiveWindow() and self._mail:
            self._mail = False
            self._update_tray()
        if e.type() is QEvent.Type.WindowStateChange:
            full = self.isMaximized() or self.isFullScreen()
            m = 0 if full else RESIZE_BORDER
            self._outer.setContentsMargins(m, m, m, m)
            name, text = ("restore", "Restore") if self.isMaximized() else ("maximize", "Maximise")
            self._max.setProperty("icon_name", name)
            self._max.setToolTip(text)
            self._max.setAccessibleName(f"{text} window")
            self._max.setIcon(icons.icon(name, self._tokens.bar_text))
        super().changeEvent(e)

    def closeEvent(self, e: QCloseEvent) -> None:
        if self._quitting or not self.tray.isVisible():
            if not self._quitting:
                e.ignore()
                self._cmd.quit()
                return
            e.accept()
            return
        e.ignore()  # keep running in the tray for calls and notifications (FR-F9-04)
        self.hide()
