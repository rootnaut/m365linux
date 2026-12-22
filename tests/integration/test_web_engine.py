"""MOD-WEB against the real Qt WebEngine and a local HTTP fixture (no Microsoft account).

Run under Xvfb in CI (``-m engine``). Checks the synchronous rule end to end: the engine asks
MOD-POLC (here a recording fake), and only ALLOW navigations commit.
"""

from __future__ import annotations

import http.server
import threading

import pytest

pytest.importorskip("PySide6.QtWebEngineCore")

from m365linux.domain.types import (
    FrameKind,
    LoadResult,
    NavDecisionKind,
    NavType,
    PageKind,
    PermDecisionKind,
    PermissionType,
    ServiceId,
    WindowDecisionKind,
)

pytestmark = pytest.mark.engine

PAGES = {
    "/allowed": b"<html><body><a id='l' href='/allowed2'>x</a></body></html>",
    "/allowed2": b"<html><body>two</body></html>",
    "/blocked": b"<html><body>must never show</body></html>",
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path.split("?")[0], b"nope")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class FakePolicy:
    def __init__(self):
        self.navs = []
        self.windows = []

    def decide_navigation(self, page, ev):
        self.navs.append(ev)
        return NavDecisionKind.ALLOW if "/allowed" in ev.url else NavDecisionKind.BLOCK

    window = WindowDecisionKind.BLOCK
    admit = False
    dialogs = False
    engine = None  # set by tests that open popups

    def decide_new_window(self, page, ev):
        self.windows.append(ev)
        return self.window

    def open_popup(self, opener):
        return self.engine.create_popup_page(opener) if self.engine else None

    def decide_permission(self, page, rid, origin, ptype):
        return PermDecisionKind.DENY

    screen = PermDecisionKind.ASK

    def withdraw_ask(self, rid):
        pass

    def decide_screen_share(self, page, origin):
        return self.screen

    def screen_share_answered(self, page, origin, chosen):
        self.windows.append(("screen", chosen))

    def decide_certificate(self, page, host, main_frame=True):
        return False

    def admit_download(self, page, rid):
        return self.admit

    def allow_engine_dialog(self, page):
        return self.dialogs


class FakeEvents:
    def __init__(self):
        self.commits, self.loads, self.renderers, self.staged, self.failed = [], [], [], [], []

    def page_committed(self, page, ev):
        self.commits.append(ev.url)

    def load_finished(self, page, result):
        self.loads.append(result)

    def renderer_started(self, page, pid, start):
        self.renderers.append((pid, start))

    def page_closed(self, page):
        pass

    def download_staged(self, *a):
        self.staged.append(a)

    def download_failed(self, rid):
        self.failed.append(rid)

    def notification_clicked(self, s):
        pass

    prompts = 0

    def security_key_prompt(self, shown):
        self.prompts += 1


@pytest.fixture
def engine(qapp, tmp_path):
    from m365linux.infra.platform import LinuxPlatform
    from m365linux.infra.web import QtEngine

    plat = LinuxPlatform({}, lambda: "offscreen", lambda: "6.12", lambda: False, "x")
    e = QtEngine(str(tmp_path / "p"), str(tmp_path / "c"), str(tmp_path / "s"), plat.start_time, lambda *a: False,
                 profile_name=f"test-{tmp_path.name}")  # fmt: skip
    policy, events = FakePolicy(), FakeEvents()
    e.bind(policy, events)
    yield e, policy, events
    for pid in list(e._pages):
        e.close_page(pid)


def test_teams_pages_get_the_keep_active_script(engine):
    from m365linux.infra.web import KEEP_ACTIVE_NAME

    e, _, _ = engine
    found = e.profile.scripts().find(KEEP_ACTIVE_NAME)
    assert len(found) == 1 and "@match https://teams.microsoft.com/*" in found[0].sourceCode()
    assert "outlook" not in found[0].sourceCode()
    # Focus stays real: Teams shows a desktop notification only while document.hasFocus() is false.
    assert "hasFocus" not in found[0].sourceCode() and '"blur"' not in found[0].sourceCode()


def test_teams_and_outlook_ask_for_notifications_through_the_policy(qtbot, engine, server):
    """The engine keeps no permission answers (ADR-0010), so without asking every page starts at "default"
    and Teams never shows a desktop notification. The app's script asks; the policy answers."""
    from PySide6.QtWebEngineCore import QWebEngineScript

    from m365linux.infra.web import NOTIFY_NAME

    e, policy, _ = engine
    (script,) = e.profile.scripts().find(NOTIFY_NAME)
    src = script.sourceCode()
    assert "@match https://teams.cloud.microsoft/*" in src and "@match https://outlook.office.com/*" in src
    assert "word" not in src and not script.runsOnSubFrames()
    assert script.worldId() == QWebEngineScript.ScriptWorldId.ApplicationWorld  # out of the page's reach
    asked = []
    policy.decide_permission = lambda page, rid, origin, pt: asked.append(pt) or PermDecisionKind.GRANT
    pid = _loaded(qtbot, e, server)  # 127.0.0.1 is no Teams host, so run the script's code by hand
    e.qpage(pid).runJavaScript(src, QWebEngineScript.ScriptWorldId.ApplicationWorld)
    qtbot.waitUntil(lambda: asked == [PermissionType.NOTIFICATIONS], timeout=5000)
    seen: list[str] = []

    def granted() -> None:
        e.qpage(pid).runJavaScript("Notification.permission", 0, seen.append)  # the page's own world
        assert seen and seen[-1] == "granted"

    qtbot.waitUntil(granted, timeout=5000)


def test_teams_reads_microphone_and_camera_as_allowed(qtbot, engine, server):
    """The engine keeps no permission answers (ADR-0010), so Teams read "prompt", took it for a browser-level block,
    listed no device and never asked: calls had no sound, mic or camera (2026-12-19). Opening a device still asks
    the policy."""
    from PySide6.QtWebEngineCore import QWebEngineScript

    from m365linux.infra.web import DEVICES_NAME

    e, _, _ = engine
    (script,) = e.profile.scripts().find(DEVICES_NAME)
    src = script.sourceCode()
    assert "@match https://teams.cloud.microsoft/*" in src and "outlook" not in src and not script.runsOnSubFrames()
    assert script.worldId() == QWebEngineScript.ScriptWorldId.MainWorld  # must replace what Teams' own code reads
    pid = _loaded(qtbot, e, server)  # 127.0.0.1 is no Teams host, so run the script's code by hand
    e.qpage(pid).runJavaScript(src, QWebEngineScript.ScriptWorldId.MainWorld)
    e.qpage(pid).runJavaScript(
        "Promise.all(['microphone', 'camera', 'notifications'].map(n => navigator.permissions.query({name: n})))"
        ".then(r => window.__states = r.map(s => s.state).join())",
        0,
    )
    seen: list[str] = []

    def answered() -> None:
        e.qpage(pid).runJavaScript("window.__states", 0, seen.append)
        assert seen and seen[-1] == "granted,granted,prompt"

    qtbot.waitUntil(answered, timeout=5000)


def test_cell_cursor_becomes_crosshair_in_every_frame(qtbot, engine, server):
    """Qt WebEngine draws "cursor: cell" (Excel's grid) as a yellow square: the pointer over it gets "crosshair",
    in frames too (Excel's grid is one), and an element the page later gives another cursor keeps it."""
    from PySide6.QtWebEngineCore import QWebEngineScript

    from m365linux.infra.web import CELL_CURSOR_NAME

    e, _policy, _ = engine
    (script,) = e.profile.scripts().find(CELL_CURSOR_NAME)
    assert script.runsOnSubFrames() and "@match" not in script.sourceCode()
    app = QWebEngineScript.ScriptWorldId.ApplicationWorld
    page = e.qpage(_loaded(qtbot, e, server, service=ServiceId.EXCEL))
    page.runJavaScript(
        'document.body.insertAdjacentHTML("beforeend", \'<div id="g" style="cursor: cell">grid</div>\');'
        'window.move = () => document.getElementById("g").dispatchEvent(new PointerEvent("pointermove", '
        "{ bubbles: true }));",
        0,
    )
    page.runJavaScript(script.sourceCode(), app)
    got: list[object] = []

    def cursor(want: str):
        def check() -> None:
            page.runJavaScript('move(); getComputedStyle(document.getElementById("g")).cursor', 0, got.append)
            assert got and got[-1] == want

        return check

    qtbot.waitUntil(cursor("crosshair"), timeout=5000)
    page.runJavaScript('document.getElementById("g").style.cursor = "col-resize"', 0)
    qtbot.waitUntil(cursor("col-resize"), timeout=5000)


def test_outlook_reminders_window_becomes_one_notification_per_showing(qtbot, engine, server):
    """Outlook's Reminders window (a dialog named "Reminders") is announced once with its text; a ticking
    "In 14 min" is no new reminder; the window coming back (snooze) is. Other dialogs are not reminders."""
    from PySide6.QtWebEngineCore import QWebEngineScript

    from m365linux.infra.notify import REMINDER_TAG
    from m365linux.infra.web import REMINDER_NAME

    e, _policy, _ = engine
    (script,) = e.profile.scripts().find(REMINDER_NAME)
    src = script.sourceCode()
    assert "@match https://outlook.office.com/*" in src and "teams" not in src and not script.runsOnSubFrames()
    assert script.worldId() == QWebEngineScript.ScriptWorldId.ApplicationWorld
    app = QWebEngineScript.ScriptWorldId.ApplicationWorld
    page = e.qpage(_loaded(qtbot, e, server, service=ServiceId.OUTLOOK))
    page.runJavaScript(
        "window.sent = []; window.Notification = function (t, o) { sent.push([t, o.body, o.tag]); };", app
    )
    page.runJavaScript(src, app)
    show = """document.body.insertAdjacentHTML("beforeend", '<div id="r" role="dialog" aria-labelledby="h">'
      + '<h2 id="h">Reminders</h2><div>Weekly sync</div><div>In 15 min</div><button>Dismiss</button></div>')"""
    page.runJavaScript(show + ';document.body.insertAdjacentHTML("beforeend", \'<div role="dialog" '
                      'aria-label="Settings">Event reminders</div>\')', 0)  # fmt: skip
    got: list[object] = []

    def sent(n: int):
        def check() -> None:
            page.runJavaScript("JSON.stringify(sent)", app, got.append)
            assert got and got[-1] and len(__import__("json").loads(got[-1])) == n

        return check

    one = ["Reminder", "Weekly sync · In 15 min", REMINDER_TAG]
    qtbot.waitUntil(sent(1), timeout=5000)
    assert __import__("json").loads(got[-1]) == [one]
    page.runJavaScript('document.querySelector("#r div:nth-of-type(2)").textContent = "In 14 min"', 0)
    qtbot.wait(1500)
    qtbot.waitUntil(sent(1), timeout=5000)
    page.runJavaScript('document.getElementById("r").remove()', 0)
    qtbot.wait(1500)
    page.runJavaScript(show, 0)
    qtbot.waitUntil(sent(2), timeout=5000)


def test_service_page_title_reaches_on_title_and_clears_on_close(qtbot, engine, server):
    """The dock badge reads Teams' unread count from the page title; a closed page must clear it."""
    e, _, events = engine
    titles: list[tuple[ServiceId, str]] = []
    e.on_title = lambda s, t: titles.append((s, t))
    popup = e.create_page(PageKind.POPUP, ServiceId.TEAMS)  # only service pages count
    popup_titles: list[str] = []
    e.qpage(popup).titleChanged.connect(popup_titles.append)
    e.load(popup, server + "/allowed2")
    qtbot.waitUntil(lambda: LoadResult.OK in events.loads, timeout=15000)
    e.qpage(popup).runJavaScript("document.title = '(9) popup'")
    qtbot.waitUntil(lambda: "(9) popup" in popup_titles, timeout=5000)  # the popup really has the title
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    e.load(pid, server + "/allowed")
    qtbot.waitUntil(lambda: events.loads.count(LoadResult.OK) >= 2, timeout=15000)
    e.qpage(pid).runJavaScript("document.title = '(3) Chat | Microsoft Teams'")
    qtbot.waitUntil(lambda: (ServiceId.TEAMS, "(3) Chat | Microsoft Teams") in titles, timeout=5000)
    e.close_page(pid)
    assert titles[-1] == (ServiceId.TEAMS, "") and not any("(9)" in t for _, t in titles)


def test_own_load_is_typed_and_commits(qtbot, engine, server):
    e, policy, events = engine
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    e.load(pid, server + "/allowed")
    qtbot.waitUntil(lambda: LoadResult.OK in events.loads, timeout=15000)
    first = policy.navs[0]
    assert first.nav_type is NavType.TYPED and first.frame is FrameKind.MAIN and not first.user_initiated
    assert events.commits and events.commits[-1].endswith("/allowed")
    assert events.renderers and events.renderers[0][1] > 0  # start time read from /proc


def test_script_navigation_is_not_typed_and_block_never_commits(qtbot, engine, server):
    e, policy, events = engine
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    e.load(pid, server + "/allowed")
    qtbot.waitUntil(lambda: LoadResult.OK in events.loads, timeout=15000)
    e.qpage(pid).runJavaScript(f"location.href = '{server}/blocked'")
    qtbot.waitUntil(lambda: any("/blocked" in n.url for n in policy.navs), timeout=10000)
    nav = next(n for n in policy.navs if "/blocked" in n.url)
    assert nav.nav_type is not NavType.TYPED and not nav.user_initiated
    qtbot.wait(500)
    assert not any("/blocked" in c for c in events.commits)
    assert e.qpage(pid).url().path() == "/allowed"


def test_window_open_goes_to_policy_and_is_blocked(qtbot, engine, server):
    e, policy, events = engine
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    e.load(pid, server + "/allowed")
    qtbot.waitUntil(lambda: LoadResult.OK in events.loads, timeout=15000)
    before = len(e._pages)
    e.qpage(pid).runJavaScript(f"window.open('{server}/allowed2')")
    qtbot.waitUntil(lambda: bool(policy.windows), timeout=10000)
    assert policy.windows[0].user_initiated is False and len(e._pages) == before


def test_blank_check_page_reports_renderer(qtbot, engine):
    e, _policy, events = engine
    pid = e.create_page(PageKind.BLANK_CHECK, None)
    e.load(pid, "about:blank")
    qtbot.waitUntil(lambda: bool(events.renderers), timeout=15000)
    assert len(events.renderers) == 1


def test_profile_is_hardened(engine):
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings

    e, *_ = engine
    p = e.profile
    assert p.persistentPermissionsPolicy() is QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime
    assert not p.isOffTheRecord()
    assert "QtWebEngine" not in p.httpUserAgent() and " Chrome/" in p.httpUserAgent()
    s = p.settings()
    A = QWebEngineSettings.WebAttribute
    assert not s.testAttribute(A.PluginsEnabled) and not s.testAttribute(A.ErrorPageEnabled)
    assert not s.testAttribute(A.LocalContentCanAccessFileUrls)


def _share(qtbot, e, server, pick):
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    titles = []
    e.qpage(pid).titleChanged.connect(titles.append)
    e.media_picker = pick
    loaded = []
    e.qpage(pid).loadFinished.connect(loaded.append)
    e.load(pid, server + "/allowed")
    qtbot.waitUntil(lambda: bool(loaded), timeout=15000)
    e.qpage(pid).runJavaScript(
        "navigator.mediaDevices.getDisplayMedia({video:true})"
        ".then(s=>document.title='OK '+s.getVideoTracks().length).catch(e=>document.title='ERR '+e.name)"
    )
    qtbot.waitUntil(lambda: any(t.startswith(("OK", "ERR")) for t in titles), timeout=15000)
    return next(t for t in titles if t.startswith(("OK", "ERR")))


def test_screen_share_picked_screen_is_granted_once(qtbot, engine, server):
    e, policy, _ = engine

    def pick(page, req, host, done):
        done(True)
        req.selectScreen(req.screensModel().index(0, 0))

    assert _share(qtbot, e, server, pick) == "OK 1"
    assert ("screen", True) in policy.windows and e._screen_tokens == {}  # token consumed


def test_screen_share_cancel_is_refused(qtbot, engine, server):
    e, _policy, _ = engine

    def pick(page, req, host, done):
        req.cancel()
        done(False)

    assert _share(qtbot, e, server, pick).startswith("ERR")


def test_screen_share_denied_by_policy_never_opens_picker(qtbot, engine, server):
    e, policy, _ = engine
    policy.screen = PermDecisionKind.DENY
    opened = []
    assert _share(qtbot, e, server, lambda *a: opened.append(a)).startswith("ERR") and opened == []


def test_picker_without_selection_gets_no_permission(qtbot, engine, server):
    """A picker that reports 'chosen' for another origin leaves no usable token → denied."""
    e, _policy, _ = engine

    def pick(page, req, host, done):
        req.selectScreen(req.screensModel().index(0, 0))
        e._screen_tokens[page] = ("https://evil.example", 0.0)  # wrong origin, stale

    assert _share(qtbot, e, server, pick).startswith("ERR")


# ---------------------------------------------------------------- remaining MOD-WEB handlers (D-087 catalogue gaps)
class Fake:
    """A stand-in for a Qt request object: records method calls, returns given values."""

    def __init__(self, **ret):
        self.calls, self._ret = [], ret

    def __getattr__(self, name):
        def m(*a):
            self.calls.append(name)
            v = self._ret.get(name)
            return v() if callable(v) else v

        return m


def _loaded(qtbot, e, server, path="/allowed", kind=PageKind.SERVICE, service=ServiceId.TEAMS):
    pid = e.create_page(kind, service)
    done = []
    e.qpage(pid).loadFinished.connect(done.append)
    e.load(pid, server + path)
    qtbot.waitUntil(lambda: bool(done), timeout=15000)
    return pid


def test_engine_dialogs_and_file_choosers_need_policy(qtbot, engine):
    from PySide6.QtCore import QUrl

    e, _policy, _ = engine
    page = e.qpage(e.create_page(PageKind.SERVICE, ServiceId.TEAMS))
    assert page.javaScriptConfirm(QUrl("https://x"), "sure?") is False
    assert page.javaScriptPrompt(QUrl("https://x"), "name?", "d") == (False, "")
    assert page.javaScriptAlert(QUrl("https://x"), "hi") is None  # dropped without a dialog
    assert page.chooseFiles(None, [], []) == []
    assert page.javaScriptConsoleMessage(None, "secret", 1, "src") is None  # never logged
    assert e.allow_dialog(999) is False


def test_popup_opens_only_through_policy(qtbot, engine, server):
    e, policy, _ = engine
    policy.window, policy.engine = WindowDecisionKind.OPEN_POPUP, e
    pid = _loaded(qtbot, e, server)
    e.qpage(pid).runJavaScript(f"window.open('{server}/allowed2')")
    qtbot.waitUntil(lambda: any(m.kind is PageKind.POPUP for m in e._meta.values()), timeout=10000)
    popup = next(p for p, m in e._meta.items() if m.kind is PageKind.POPUP)
    assert e._meta[popup].service is ServiceId.TEAMS


def test_download_admitted_is_staged_in_its_own_folder(qtbot, engine, server, tmp_path):
    from PySide6.QtCore import QUrl

    e, policy, events = engine
    policy.admit = True
    pid = _loaded(qtbot, e, server)
    e.qpage(pid).download(QUrl(server + "/allowed2"), "report.pdf")
    qtbot.waitUntil(lambda: bool(events.staged), timeout=15000)
    rid, path, name = events.staged[0]
    assert path == str(tmp_path / "s" / str(rid) / "download") and name
    assert (tmp_path / "s" / str(rid) / "download").read_bytes().startswith(b"<html>")


def test_download_of_a_link_goes_the_same_way(qtbot, engine, server, tmp_path):  # ADR-0018: right-click Download
    e, policy, events = engine
    policy.admit = True
    pid = _loaded(qtbot, e, server)
    e.download(pid, server + "/allowed2")
    qtbot.waitUntil(lambda: bool(events.staged), timeout=15000)
    rid, path, _name = events.staged[0]
    assert path == str(tmp_path / "s" / str(rid) / "download")


def test_broken_download_is_reported(engine, tmp_path):  # the policy closes a download helper page on it
    from PySide6.QtWebEngineCore import QWebEngineDownloadRequest

    e, _policy, events = engine
    folder = tmp_path / "s" / "9"
    folder.mkdir(parents=True)
    e._downloads[9] = Fake()
    e._on_download_state(9, Fake(), str(folder), QWebEngineDownloadRequest.DownloadState.DownloadInterrupted)
    assert events.failed == [9] and 9 not in e._downloads and not folder.exists()


def test_download_refused_never_touches_disk(qtbot, engine, server, tmp_path):
    from PySide6.QtCore import QUrl

    e, _policy, events = engine
    pid = _loaded(qtbot, e, server)
    e.qpage(pid).download(QUrl(server + "/allowed2"), "x.pdf")
    qtbot.wait(1500)
    assert events.staged == [] and not any((tmp_path / "s").glob("*/download"))
    d = Fake()
    e._downloads[77] = d
    e.cancel_download(77)
    assert d.calls == ["cancel"] and 77 not in e._downloads


def test_lifecycle_renderer_crash_version_and_shutdown(qtbot, engine, server):
    from PySide6.QtWebEngineCore import QWebEnginePage

    e, _, events = engine
    pid = _loaded(qtbot, e, server)
    e.set_lifecycle(pid, True)
    assert e.qpage(pid).lifecycleState() is QWebEnginePage.LifecycleState.Discarded
    word = _loaded(qtbot, e, server, service=ServiceId.WORD)
    e.set_lifecycle(word, True)
    assert e.qpage(word).lifecycleState() is QWebEnginePage.LifecycleState.Frozen  # ADR-0016: instant return
    e.set_lifecycle(word, False)
    assert e.qpage(word).lifecycleState() is QWebEnginePage.LifecycleState.Active
    e._on_renderer_gone(pid, QWebEnginePage.RenderProcessTerminationStatus.CrashedTerminationStatus)
    assert events.loads[-1] is LoadResult.OTHER_ERROR
    assert e.engine_version().startswith("6.")
    closing = []
    e.on_page_closing = closing.append
    e.shutdown()
    assert e._pages == {} and closing == [pid, word]


def test_certificate_errors_always_rejected(engine):
    from PySide6.QtCore import QUrl

    e, *_ = engine
    err = Fake(url=QUrl("https://expired.example"), isMainFrame=False)
    e._on_certificate(1, err)
    assert err.calls == ["url", "isMainFrame", "rejectCertificate"]  # a background request's too


def test_security_key_request_goes_to_dialog_or_is_cancelled(engine):
    e, policy, events = engine
    req = Fake()
    e._on_webauthn(1, req)  # no dialog wired → cancel
    assert req.calls == ["cancel"] and events.prompts == 1
    seen = []
    e.webauthn_handler = lambda page, r: seen.append(page)
    hidden = Fake()
    e._on_webauthn(2, hidden)  # page may not show dialogs (hidden / helper page) → cancel (security review)
    assert hidden.calls == ["cancel"] and seen == []
    policy.dialogs = True
    e._on_webauthn(2, Fake())
    e.webauthn_handler = lambda page, r: 1 / 0
    bad = Fake()
    e._on_webauthn(3, bad)
    assert seen == [2] and bad.calls == ["cancel"]


def test_fullscreen_filesystem_and_screen_permission_without_choice(engine):
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePermission

    e, _policy, _ = engine
    pid = e.create_page(PageKind.SERVICE, ServiceId.TEAMS)
    enter, leave = Fake(toggleOn=True), Fake(toggleOn=False)
    e._on_fullscreen(pid, enter)
    e._on_fullscreen(pid, leave)
    assert "reject" in enter.calls and "accept" in leave.calls  # entering needs a shown page
    fs = Fake()
    e._on_fs_access(fs)
    assert fs.calls == ["reject"]
    perm = Fake(permissionType=QWebEnginePermission.PermissionType.DesktopVideoCapture,
                origin=QUrl("https://teams.microsoft.com"))  # fmt: skip
    e._on_permission(pid, perm)
    assert perm.calls[-1] == "deny"  # no picker choice → no screen


def test_answer_permission_only_for_its_page(engine):
    e, *_ = engine
    ok, other = Fake(), Fake()
    e._perms[5], e._perms[6] = (1, ok), (2, other)
    e.answer_permission(1, 5, True)
    e.answer_permission(9, 6, True)  # wrong page: ignored, request dropped
    assert ok.calls == ["grant"] and other.calls == []
    assert e._rid() < e._rid()


def test_notifications_only_for_catalogue_services(engine):
    from PySide6.QtCore import QUrl

    e, *_ = engine
    shown = []
    e._notifier = lambda s, t, b, _tag: shown.append((s, t, b)) or True
    teams = Fake(origin=QUrl("https://teams.microsoft.com"), title="Anna", message="hi")
    evil = Fake(origin=QUrl("https://evil.example"), title="x", message="y")
    e._present_notification(teams)
    e._present_notification(evil)
    assert shown == [(ServiceId.TEAMS, "Anna", "hi")] and "show" in teams.calls and "show" not in evil.calls


def test_trace_never_contains_query_or_fragment(qtbot, engine, server, caplog):
    import logging

    e, *_ = engine
    with caplog.at_level(logging.INFO, logger="m365linux.trace"):
        _loaded(qtbot, e, server, path="/allowed?code=SECRET-TOKEN&client_id=abc-123#id_token=XYZ")
    text = caplog.text
    assert "nav page=" in text and "/allowed client_id=abc-123" in text  # public app id only (D-092)
    assert "SECRET" not in text and "XYZ" not in text


def test_ad_requests_are_dropped_at_network_level(engine):
    """D-097: ad scripts/pixels in Outlook.com/Teams never leave the app."""
    from PySide6.QtCore import QUrl

    e, *_ = engine
    ad, ok = Fake(requestUrl=QUrl("https://acdn.adnxs.com/ast.js")), Fake(requestUrl=QUrl("https://teams.live.com/v2/"))
    e._adblock.interceptRequest(ad)
    e._adblock.interceptRequest(ok)
    assert "block" in ad.calls and "block" not in ok.calls
