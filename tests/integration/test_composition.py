"""MOD-MAIN phase 2 built in-process (real Qt WebEngine, isolated folders, no network)."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6.QtWebEngineCore")

from m365linux.app.types import GateState
from m365linux.boot import guard
from m365linux.domain.paths import app_paths
from m365linux.domain.types import PermissionType, ServiceId

pytestmark = pytest.mark.engine


@pytest.fixture
def wired(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from m365linux.main import gui
    from m365linux.ui.theme import LIGHT

    exits: list[int] = []
    monkeypatch.setattr(QApplication, "exit", exits.append)  # the app's own quit must not stop the test runner

    env = {"HOME": str(tmp_path)}
    paths = app_paths(env)
    assert guard.make_private_dirs(paths)
    restarts = []
    restarter = gui.Restarter(start_detached=lambda p, a, c: restarts.append((p, a, c)) or True,
                              exit_app=lambda code: restarts.append(("exit", code)), env=env)  # fmt: skip
    w = gui.build(paths, restarter=restarter, tokens=LIGHT, animate=False, env=env)
    yield w, restarts
    w.window.hide()
    w.shutdown()


def test_start_passes_the_real_sandbox_gate_and_shows_welcome(qtbot, wired):
    from m365linux.main import gui

    w, _ = wired
    assert gui.start(w) is GateState.PENDING
    qtbot.waitUntil(lambda: w.start.gate_state() is GateState.PASSED, timeout=20000)
    assert w.window.stack.currentWidget() is w.window.welcome
    assert [s for s, _ in w.window._buttons][:2] == [ServiceId.TEAMS, ServiceId.OUTLOOK]


def test_signout_failed_marker_is_consumed_and_reported(qtbot, wired):
    from m365linux.app.services import SIGNOUT_FAILED_SUFFIX
    from m365linux.main import gui

    w, _ = wired
    marker = w.paths.wipe_marker + SIGNOUT_FAILED_SUFFIX
    assert w.files.write_marker(marker)
    gui.start(w)
    assert not w.files.has_marker(marker)
    qtbot.waitUntil(lambda: w.start.gate_state() is GateState.PASSED, timeout=20000)
    assert w.window.bar.isVisibleTo(w.window) and "sign-out" in w.window.bar._title.text().lower()


def test_wipe_failure_refuses_to_start(wired):
    from m365linux.main import gui

    w, _ = wired
    assert gui.start(w, wipe_failed=True) is GateState.FAILED
    assert not w.window.isVisible()


def test_restarter_starts_isolated_instance_from_home_then_exits(qtbot, wired):
    from m365linux.main.gui import SELF_ARGS

    w, restarts = wired
    w.workspace._session._restart.restart()
    qtbot.waitUntil(lambda: ("exit", 0) in restarts, timeout=2000)
    _program, args, cwd = restarts[0]
    assert list(args) == SELF_ARGS and cwd == str(w.paths.data).split("/.local")[0]


def test_restarter_failure_raises():
    from m365linux.main import gui

    r = gui.Restarter(start_detached=lambda *a: False, exit_app=lambda c: None, env={})
    with pytest.raises(OSError):
        r.restart()
    gui._restart_now(r)  # the scale prompt's Restart button: logged, never raised into Qt


def test_scale_change_on_x11_offers_a_restart(qtbot, wired):
    """Qt's X11 backend keeps its first pointer size: docking a laptop left the pointer twice as big (2026-12-02)."""
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() != "xcb":
        pytest.skip("X11 only: Wayland follows the scale itself")
    w, restarts = wired
    w.window.on_scale_changed()
    assert w.window.bar.isVisibleTo(w.window) and w.window.bar._action.text() == "Restart"
    w.window.bar._action.click()
    qtbot.waitUntil(lambda: ("exit", 0) in restarts, timeout=2000)


def test_clock_schedules_cancels_and_survives_errors(qtbot):
    from m365linux.main import gui

    c = gui.QtClock()
    ran = []
    c.schedule(0.01, lambda: ran.append("a"))
    t = c.schedule(0.01, lambda: ran.append("cancelled"))
    c.cancel(t)
    c.schedule(0.01, lambda: 1 / 0)  # logged, never raised into Qt
    qtbot.waitUntil(lambda: ran == ["a"], timeout=1000)
    qtbot.wait(50)
    assert ran == ["a"] and c.now_utc().tzinfo is not None and c.monotonic() > 0


def test_relay_forwards_every_command_and_refuses_before_wiring():
    from m365linux.main import gui

    r = gui.CommandRelay()
    with pytest.raises(RuntimeError):
        r.sign_in()

    class Target:
        def __init__(self):
            self.calls = []

        def __getattr__(self, name):
            return lambda *a: self.calls.append((name, *a))

    t = Target()
    r.target = t  # type: ignore[assignment]
    r.sign_in(), r.sign_out(), r.wipe_offline(), r.select_service(ServiceId.WORD), r.retry(ServiceId.WORD)
    r.retry_org(), r.apply_settings({}), r.revoke_permission("https://x", PermissionType.MIC)
    r.report_crash(), r.show_window(), r.quit()
    assert [c[0] for c in t.calls] == ["sign_in", "sign_out", "wipe_offline", "select_service", "retry", "retry_org",
                                        "apply_settings", "revoke_permission", "report_crash", "show_window", "quit"]  # fmt: skip


def test_clock_leaves_no_timers_behind(qtbot):
    """Audit 2026-11-28: every task leaked a QTimer, so long sessions got slower."""
    from PySide6.QtCore import QTimer

    from m365linux.main import gui

    c = gui.QtClock()
    for _ in range(200):
        c.schedule(0, lambda: None)
    c.cancel(c.schedule(10, lambda: None))
    qtbot.waitUntil(lambda: not c.findChildren(QTimer), timeout=2000)


def test_second_launch_hands_link_to_running_app(qtbot, tmp_path):
    """D-101: main._hand_to_running → LinkServer → callback, over the private socket."""
    import threading

    from m365linux.main import _hand_to_running
    from m365linux.main.gui import LinkServer

    got = []
    path = str(tmp_path / "links.sock")
    _srv = LinkServer(path, got.append)
    link = "msteams:/l/meetup-join/19%3ameeting_abc%40thread.v2/0"
    codes = []
    t = threading.Thread(target=lambda: codes.append(_hand_to_running(path, link)))
    t.start()
    qtbot.waitUntil(lambda: got == [link], timeout=5000)
    t.join(5)
    assert codes == [0]
    assert _hand_to_running(str(tmp_path / "nobody.sock"), link) != 0
    # Started again from the menu or dock while in the tray: an empty line (the app then shows its window).
    t = threading.Thread(target=lambda: codes.append(_hand_to_running(path, "")))
    t.start()
    qtbot.waitUntil(lambda: got == [link, ""], timeout=5000)
    t.join(5)
    assert codes[-1] == 0
