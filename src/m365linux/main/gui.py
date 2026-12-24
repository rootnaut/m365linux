"""MOD-MAIN phase 2 (FN-MAIN-02): Qt adapters, coordinators and services wired together.

Split from ``main/__init__.py`` so the composition root can be built and inspected in tests
(``build`` + ``start``) without spawning a process. RestartPort (P-13) and ClockPort (P-14) live here.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from PySide6 import QtWebEngineWidgets  # noqa: F401  (must load before QApplication)
from PySide6.QtCore import QCoreApplication, QObject, QProcess, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication

from m365linux import PROJECT_URL, RELEASES_URL, VERSION_URL, __version__
from m365linux.app.policy import PolicyCoordinator
from m365linux.app.services import (
    SIGNOUT_FAILED_SUFFIX,
    CrashService,
    DownloadService,
    OrgService,
    SessionService,
    UpdateService,
)
from m365linux.app.startup import StartupCoordinator
from m365linux.app.types import GateState, PageId, StartupInput, TimerId
from m365linux.app.workspace import WorkspaceCoordinator
from m365linux.boot import guard
from m365linux.domain.msg import message
from m365linux.domain.types import AppPaths, MessageKey, PermissionType, ServiceId, Settings
from m365linux.infra import codec
from m365linux.infra.audit import JsonlAudit
from m365linux.infra.ext import DesktopBrowser
from m365linux.infra.net import HttpsClient
from m365linux.infra.notify import DockIcon, LauncherBadge, TrayNotifier, canberra_player, gio_sender
from m365linux.infra.platform import LinuxPlatform, snap_confined
from m365linux.infra.stores import CrashStore, IniStore, LocalFiles
from m365linux.infra.web import QtEngine
from m365linux.ui import icons, theme
from m365linux.ui.authui import AuthUi
from m365linux.ui.dialogs import Dialogs
from m365linux.ui.theme import Tokens
from m365linux.ui.window import MainWindow

log = logging.getLogger("m365linux")
# Isolated mode: no current folder on sys.path, no PYTHON* variables, no user site (untrusted search path).
SELF_ARGS = ["-I", "-m", "m365linux"]


# ---------------------------------------------------------------- P-14 clock
class QtClock(QObject):
    def __init__(self) -> None:
        super().__init__()
        self._timers: dict[TimerId, QTimer] = {}
        self._next = 0

    def now_utc(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    def schedule(self, delay_s: float, fn: Callable[[], None]) -> TimerId:
        self._next += 1
        tid = self._next
        t = QTimer(self)
        t.setSingleShot(True)

        def fire() -> None:
            self._timers.pop(tid, None)
            t.deleteLater()  # one timer per task: never keep it (leaked 1 object per navigation)
            try:
                fn()
            except Exception:
                log.exception("scheduled task failed")

        t.timeout.connect(fire)
        t.start(max(0, int(delay_s * 1000)))
        self._timers[tid] = t
        return tid

    def cancel(self, t: TimerId) -> None:
        timer = self._timers.pop(t, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()


# ---------------------------------------------------------------- P-13 restart
def _start_detached(program: str, args: Sequence[str], cwd: str) -> bool:
    ok, _pid = QProcess.startDetached(program, list(args), cwd)
    return bool(ok)


class Restarter:
    """Start a new instance (it waits for our lock, then MOD-BOOT wipes) and quit this one."""

    def __init__(
        self,
        start_detached: Callable[[str, Sequence[str], str], bool] = _start_detached,
        exit_app: Callable[[int], None] = QApplication.exit,
        env: Mapping[str, str] = os.environ,
    ) -> None:
        self._start = start_detached
        self._exit = exit_app
        self._env = env

    def restart(self) -> None:
        if not self._start(sys.executable, SELF_ARGS, self._env.get("HOME") or "/"):
            raise OSError("restart failed")
        QTimer.singleShot(0, lambda: self._exit(0))


def _restart_now(r: Restarter) -> None:
    try:
        r.restart()
    except OSError:
        log.warning("restart failed")  # the app keeps running; quitting and starting it again still works


# ---------------------------------------------------------------- P-16 relay for the window
class CommandRelay:
    """UserCommandPort for the window, bound to MOD-WSC once it exists."""

    def __init__(self) -> None:
        self.target: WorkspaceCoordinator | None = None

    def _t(self) -> WorkspaceCoordinator:
        if self.target is None:
            raise RuntimeError("not wired")
        return self.target

    def sign_in(self) -> None:
        self._t().sign_in()

    def sign_out(self) -> None:
        self._t().sign_out()

    def wipe_offline(self) -> None:
        self._t().wipe_offline()

    def select_service(self, s: ServiceId) -> None:
        self._t().select_service(s)

    def retry(self, s: ServiceId) -> None:
        self._t().retry(s)

    def retry_org(self) -> None:
        self._t().retry_org()

    def download_link(self, page: PageId, url: str) -> None:
        self._t().download_link(page, url)

    def apply_settings(self, raw: Mapping[str, object]) -> None:
        self._t().apply_settings(raw)

    def revoke_permission(self, origin: str, ptype: PermissionType) -> None:
        self._t().revoke_permission(origin, ptype)

    def check_updates(self, done: Callable[[str | None, bool], None]) -> None:
        self._t().check_updates(done)

    def report_crash(self) -> None:
        self._t().report_crash()

    def show_window(self) -> None:
        self._t().show_window()

    def quit(self) -> None:
        self._t().quit()


# ---------------------------------------------------------------- links from a second launch (D-101)
class LinkServer(QObject):
    """Receives one line per connection from a second launch (``main._hand_to_running``): a Teams link,
    or an empty line when the app was simply started again.

    The socket lives in the private 0700 runtime folder (MOD-BOOT) and only the owner may connect; the
    text is untrusted anyway: at most 4 KB, and the core's ``meeting_link`` decides what opens."""

    def __init__(self, path: str, on_link: Callable[[str], None]) -> None:
        super().__init__()
        self._on_link = on_link
        QLocalServer.removeServer(path)  # a stale socket from a crash
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(path):
            log.warning("link server unavailable")
        self.server.newConnection.connect(self._accept)

    def _accept(self) -> None:
        sock = self.server.nextPendingConnection()
        buf = bytearray()

        def read() -> None:
            buf.extend(bytes(sock.readAll().data())[: 4096 - len(buf)])
            if b"\n" in buf or len(buf) >= 4096:
                sock.disconnectFromServer()
                text = bytes(buf).split(b"\n", 1)[0].decode("utf-8", "replace")
                try:
                    self._on_link(text)
                except Exception:
                    log.exception("opening link failed")

        sock.readyRead.connect(read)
        sock.disconnected.connect(sock.deleteLater)


# ---------------------------------------------------------------- the wired application
@dataclass
class Wiring:
    paths: AppPaths
    clock: QtClock
    files: LocalFiles
    engine: QtEngine
    window: MainWindow
    dialogs: Dialogs
    relay: CommandRelay
    policy: PolicyCoordinator
    workspace: WorkspaceCoordinator
    start: StartupCoordinator
    crash: CrashService
    default_dir: str

    def shutdown(self) -> None:
        self.dialogs.dismiss_all()
        self.engine.shutdown()


def build(
    paths: AppPaths,
    *,
    restarter: Restarter | None = None,
    tokens: Tokens | None = None,
    animate: bool | None = None,
    env: Mapping[str, str] = os.environ,
) -> Wiring:
    """Build every adapter, coordinator and service and connect them (needs a QApplication)."""
    clock = QtClock()
    store = IniStore(paths.settings_file, paths.profile_state_file)
    files = LocalFiles()
    audit = JsonlAudit(paths.audit_dir)
    crash_store = CrashStore(paths.crash_dir)
    browser = DesktopBrowser()
    net = HttpsClient()
    holder: dict[str, TrayNotifier] = {}
    plat: list[LinuxPlatform] = []
    engine = QtEngine(
        paths.profile,
        paths.cache,
        paths.staging,
        start_time_of=lambda pid: plat[0].start_time(pid),
        notifier=lambda s, title, body, tag: holder["n"].show(s, title, body, tag) if "n" in holder else False,
    )
    platform = LinuxPlatform(env, QGuiApplication.platformName, engine.engine_version,
                             lambda: holder["n"].available() if "n" in holder else False,
                             " ".join([sys.executable, *SELF_ARGS]))  # fmt: skip
    plat.append(platform)

    relay = CommandRelay()
    icon = icons.logo_icon()
    policy_ref: list[PolicyCoordinator] = []
    window = MainWindow(
        relay,
        engine.qpage,
        lambda page: policy_ref[0].close_page(page),
        icon,
        remembered=lambda: policy_ref[0].remembered,
        settings=lambda: relay.target.settings if relay.target else Settings(),
        tokens=theme.tokens() if tokens is None else tokens,
        animate=theme.animations_enabled() if animate is None else animate,
    )
    notifier = TrayNotifier(
        window.tray,
        on_click=lambda s: policy_ref[0].notification_clicked(s),
        icon_for=icons.alert_icon,
        send=gio_sender(),
        play=canberra_player(),
    )
    holder["n"] = notifier
    snap = snap_confined()
    if snap:  # the .deb links the system's OpenH264; the snap downloads Cisco's when asked (ADR-0020)
        window.codec = codec.OpenH264(net, clock, paths.codec_file)
    dialogs = Dialogs(window)
    authui = AuthUi(window, keys_off=lambda: bool(platform.snap_off(("u2f-devices",))))

    policy = PolicyCoordinator(engine, window, dialogs, audit, browser, clock)
    policy_ref.append(policy)
    restart = restarter or Restarter(env=env)
    session = SessionService(files, audit, clock, restart, paths, window)
    updates = UpdateService(net, window, browser, clock, __version__, VERSION_URL, RELEASES_URL)  # opt-in (D-079)
    home = env.get("HOME", "")
    issue_url = f"{PROJECT_URL}/issues/new" if PROJECT_URL else ""
    crash = CrashService(crash_store, dialogs, browser, audit, clock, (home,) if home else (), paths.runtime,
                         __version__, issue_url)  # fmt: skip
    ws = WorkspaceCoordinator(policy, window, store, audit, clock, notifier, platform, session, updates, crash)
    org = OrgService(dialogs, audit, clock, ws.on_org_result, load=policy.app_load)
    ws.set_org_service(org)
    dl_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
    default_dir = dl_dir or os.path.join(home, "Downloads")
    downloads = DownloadService(dialogs, files, window, audit, clock, paths.staging, default_dir)
    policy.set_hooks(ws)
    policy.set_downloads(downloads)
    start = StartupCoordinator(policy, ws, window, dialogs, store, audit, clock, platform, updates, crash)
    relay.target = ws

    # direct adapter links (decisions stay synchronous, 03 §2.3)
    engine.bind(policy, policy)
    engine.webauthn_handler = authui.handle
    engine.media_picker = dialogs.pick_screen
    engine.on_page_closing = window.detach_page
    active = Qt.ApplicationState.ApplicationActive
    badge = LauncherBadge(lambda: QGuiApplication.applicationState() == active, snap)

    def titled(s: ServiceId, title: str) -> None:
        badge.on_title(s, title)
        window.set_unread(badge.unread())

    engine.on_title = titled
    dock = DockIcon(lambda s, size: icons.alert_image(s, size, dot=0.45))  # smaller than the tray's: the dock is big

    def alerted(s: ServiceId) -> None:  # the dock wiggles until the user is back
        window.attention(s)
        badge.alert(s)
        # Owner's rule: Teams shows its unread number at the dock icon's top right (the badge above), mail the
        # Outlook glyph at its bottom right; in the snap, which can't change the icon, mail adds to the number.
        if s is ServiceId.OUTLOOK and QGuiApplication.applicationState() != active:
            dock.show(s)

    def came_back(state: Qt.ApplicationState) -> None:
        if state == active:
            badge.on_active()
            dock.clear()

    notifier.on_shown = alerted
    app = QGuiApplication.instance()
    if isinstance(app, QGuiApplication):
        app.applicationStateChanged.connect(came_back)
        app.aboutToQuit.connect(dock.clear)
    if QGuiApplication.platformName() == "xcb":
        # Qt's X11 backend keeps the pointer size it started with: started at 2x, then docked to a 1x screen, the
        # pointer stayed twice as big [Verified 2026-12-02 on Xvfb]. Only a restart reloads it; Wayland follows.
        scale = message(MessageKey.SCALE_CHANGED)  # bar only: no tray pop-up for a pointer size
        window.on_scale_changed = lambda: window.bar.show_message(scale, lambda: _restart_now(restart), "Restart")
    return Wiring(paths, clock, files, engine, window, dialogs, relay, policy, ws, start, crash, default_dir)


def start(
    w: Wiring, removed_env: tuple[str, ...] = (), wipe_failed: bool = False, open_url: str | None = None
) -> GateState:
    """Start-up phase 2 (03 §5.2): read the sign-out marker, show the window, run the gate."""
    failed_marker = w.paths.wipe_marker + SIGNOUT_FAILED_SUFFIX
    signout_failed = w.files.has_marker(failed_marker)
    if signout_failed:
        w.files.delete_file(failed_marker)
    inp = StartupInput(
        mode="normal",
        removed_env=removed_env,
        wipe_failed=wipe_failed,
        previous_session_exists=os.path.exists(w.paths.profile_state_file),
        default_dir=w.default_dir,
        signout_server_failed=signout_failed,
    )
    w.window.show()
    state = w.start.begin(inp)
    if state is GateState.FAILED:
        w.window.hide()
    w.window.set_tab_bar(w.workspace.settings.tab_bar)
    if open_url and state is not GateState.FAILED:
        w.workspace.open_link(open_url)  # waits for the start-up gate inside MOD-WSC
    return state


def run(res: guard.BootResult) -> int:  # pragma: no cover - exercised by the smoke start
    paths = res.paths
    if paths is None:
        raise RuntimeError("boot returned no paths")
    # MOD-BOOT removed any user value. GPU rasterization: Excel and Word draw on canvases, and CPU raster
    # made typing and scrolling lag. Chromium's driver blocklist still applies (bad drivers stay on CPU).
    # The Snap Store grants no engine sandbox: in the snap, snapd's confinement is the boundary (ADR-0019).
    snap = snap_confined()
    # Timers: a closed or minimised window's pages count as hidden, and Chromium slows a hidden page's timers down to
    # one wake-up a minute after 5 minutes; a call can end before Teams gets to show it.
    flags = "--enable-gpu-rasterization --disable-background-timer-throttling" + (" --no-sandbox" if snap else "")
    if snap and codec.ready(paths.codec_file):
        os.environ[codec.ENV] = paths.codec_file  # the engine's loader opens Cisco's binary from here
    elif snap:
        flags += " --disable-features=WebRTC-H264WithOpenH264FFmpeg"  # no encoder: Teams must not pick H.264
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0] if sys.argv else "m365linux"])  # user arguments never reach Qt
    app.setApplicationName("m365linux")
    # No display name: Qt would append " — M365 Linux" to every window title ("Settings — M365 Linux").
    app.setDesktopFileName("m365linux")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(icons.logo_icon())
    w = build(paths)
    QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _s: w.window.apply_theme(theme.tokens()))
    w.crash.install()
    app.aboutToQuit.connect(w.shutdown)
    # Logout/shutdown send SIGTERM: quit through Qt so the engine saves cookies and sign-in tokens
    # first (killed mid-write = "sign in again" next day; teams-for-linux #1357, D-098). The idle timer
    # lets Python run its signal handlers while Qt's event loop is in C++.
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: app.quit())
    tick = QTimer()
    tick.timeout.connect(lambda: None)
    tick.start(250)
    links = LinkServer(paths.link_socket, w.workspace.open_link)  # noqa: F841 (kept alive)
    start(w, res.removed_env_names, res.wipe_status is guard.WipeStatus.FAILED, res.open_url)
    return app.exec()
