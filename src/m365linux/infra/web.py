"""MOD-WEB — Qt WebEngine adapter (FN-WEB-01…08); implements EnginePort (P-03).

Everything that touches Qt WebEngine lives here. It decides nothing: every engine request goes to
MOD-POLC **synchronously** inside the Qt handler (03 §2.3, verified SPIKE-001 E12), and exactly one
accept/reject follows. Any exception → reject/deny/cancel (fail closed).

Adapter rules (ports.py): ``NavType.TYPED`` is reported only for this adapter's own ``load()``; page
ids are never reused; everything runs on the GUI thread.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

import shiboken6
from PySide6.QtCore import QObject, QUrl, QUrlQuery
from PySide6.QtWebEngineCore import (
    QWebEngineCertificateError,
    QWebEngineDesktopMediaRequest,
    QWebEngineDownloadRequest,
    QWebEngineFileSystemAccessRequest,
    QWebEngineFullScreenRequest,
    QWebEngineLoadingInfo,
    QWebEngineNavigationRequest,
    QWebEngineNewWindowRequest,
    QWebEngineNotification,
    QWebEnginePage,
    QWebEnginePermission,
    QWebEngineProfile,
    QWebEngineScript,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
    QWebEngineWebAuthUxRequest,
    qWebEngineVersion,
)

from m365linux.app.ports import EngineEventPort, PolicyPort
from m365linux.app.types import PageId
from m365linux.domain import catalogue as cat
from m365linux.domain.types import (
    CommitEvent,
    FrameKind,
    LoadResult,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    NewWindowEvent,
    PageKind,
    PermDecisionKind,
    PermissionType,
    ServiceId,
    UtilityPurpose,
    WindowDecisionKind,
)
from m365linux.domain.url import parse_url
from m365linux.infra.notify import REMINDER_TAG

log = logging.getLogger(__name__)
trace = logging.getLogger("m365linux.trace")  # off unless started with --trace (D-089); stderr only


def trace_url(u: QUrl) -> str:
    """scheme://host/path only: query and fragment carry sign-in tokens and are never traced.
    The one exception is ``client_id``: a public app identifier, needed to allow-list sign-ins (D-092)."""
    out = f"{u.scheme()}://{u.host()}{u.path()}" if u.host() else f"{u.scheme()}:{u.path()}"
    cid = QUrlQuery(u).queryItemValue("client_id")
    return f"{out} client_id={cid[:64]}" if cid else out


PROFILE_NAME = "m365linux"
_ERR_ABORTED = -3  # Chromium net::ERR_ABORTED: our own reject or a replaced navigation, not a failure
_RECENT_ALLOWED = 16
SCREEN_TOKEN_S = 30.0
_FREEZE_ONLY = frozenset({ServiceId.WORD, ServiceId.EXCEL})

_NAV_TYPES = {
    QWebEngineNavigationRequest.NavigationType.LinkClickedNavigation: NavType.LINK,
    QWebEngineNavigationRequest.NavigationType.TypedNavigation: NavType.TYPED,
    QWebEngineNavigationRequest.NavigationType.FormSubmittedNavigation: NavType.FORM,
    QWebEngineNavigationRequest.NavigationType.BackForwardNavigation: NavType.BACK_FORWARD,
    QWebEngineNavigationRequest.NavigationType.ReloadNavigation: NavType.RELOAD,
    QWebEngineNavigationRequest.NavigationType.RedirectNavigation: NavType.REDIRECT,
    QWebEngineNavigationRequest.NavigationType.OtherNavigation: NavType.OTHER,
}
_PT = QWebEnginePermission.PermissionType
_PERMS: dict[QWebEnginePermission.PermissionType, tuple[PermissionType, ...]] = {
    _PT.MediaAudioCapture: (PermissionType.MIC,),
    _PT.MediaVideoCapture: (PermissionType.CAMERA,),
    _PT.MediaAudioVideoCapture: (PermissionType.MIC, PermissionType.CAMERA),
    _PT.DesktopVideoCapture: (PermissionType.SCREEN,),
    _PT.DesktopAudioVideoCapture: (PermissionType.SCREEN,),
    _PT.Notifications: (PermissionType.NOTIFICATIONS,),
    _PT.ClipboardReadWrite: (PermissionType.CLIPBOARD_RW,),
    _PT.Geolocation: (PermissionType.GEOLOCATION,),
}


def url_text(u: QUrl) -> str:
    return u.toString(QUrl.ComponentFormattingOption.FullyEncoded)


def origin_text(u: QUrl) -> str:
    port = u.port()
    default = {"https": 443, "http": 80}.get(u.scheme())
    suffix = f":{port}" if port not in (-1, default) else ""
    return f"{u.scheme()}://{u.host(QUrl.ComponentFormattingOption.FullyEncoded)}{suffix}"


@dataclass
class _Meta:
    kind: PageKind
    service: ServiceId | None
    own_load: str | None = None  # URL of our pending load(): the only TYPED navigation
    allowed: list[str] = field(default_factory=list)  # recently ALLOWed main-frame URLs
    committed_origin: str | None = None
    reported_pid: int = 0


def _matches(*services: ServiceId) -> str:
    return "".join(f"// @match https://{h}/*\n" for s in services for h in sorted(cat.get_service(s).hosts))


KEEP_ACTIVE_NAME = "m365linux-keep-teams-active"
# Teams goes "Away" when its page is hidden or sees no input for 5 minutes (its IdleTracker: visibilitychange, and
# scroll/wheel/touch/mousemove/keydown) [Verified 2026-12-11 in Teams' code]. Teams pages always see a visible page and
# a small sign of activity every 4 minutes, so the status changes only when the user changes it (or Teams sets Busy for
# a meeting). Focus stays real: Teams shows a desktop notification only while document.hasFocus() is false.
# Teams hosts only (@match), main frame only.
KEEP_ACTIVE_JS = (
    "// ==UserScript==\n// @name m365linux-keep-teams-active\n"
    + _matches(ServiceId.TEAMS)
    + "// @run-at document-start\n// ==/UserScript==\n"
    + """(() => {
  const D = Document.prototype;
  const fixed = (obj, name, value) => Object.defineProperty(obj, name, { configurable: true, get: () => value });
  fixed(D, "hidden", false);
  fixed(D, "webkitHidden", false);
  fixed(D, "visibilityState", "visible");
  fixed(D, "webkitVisibilityState", "visible");
  const stop = (e) => { if (e.target === window || e.target === document) e.stopImmediatePropagation(); };
  for (const t of ["visibilitychange", "webkitvisibilitychange"]) window.addEventListener(t, stop, true);
  setInterval(() => document.dispatchEvent(new MouseEvent("mousemove", { bubbles: true })), 240000);
})();
"""
)

DEVICES_NAME = "m365linux-teams-devices"
# The engine keeps no permission answers (ADR-0010), so Teams' pages always read "prompt" for microphone and camera.
# Teams (since mid-December 2026) takes "prompt" for a browser-level block: it lists no device and never asks, so
# calls had no sound, mic, camera or sharing [Verified 2026-12-19 in Teams' code and log]. Teams reads "granted";
# opening a device still goes through MOD-PERM, which grants a remembered answer or asks.
DEVICES_JS = (
    "// ==UserScript==\n// @name m365linux-teams-devices\n"
    + _matches(ServiceId.TEAMS)
    + "// @run-at document-start\n// ==/UserScript==\n"
    + """(() => {
  const query = Permissions.prototype.query;
  Permissions.prototype.query = async function (d) {
    const s = await query.call(this, d);
    if (s.state === "prompt" && d && (d.name === "microphone" || d.name === "camera"))
      Object.defineProperty(s, "state", { configurable: true, get: () => "granted" });
    return s;
  };
})();
"""
)

NOTIFY_NAME = "m365linux-ask-notifications"
# The engine keeps no permission answers (ADR-0010), so every Teams/Outlook page started with Notification.permission
# "default": Teams checks for "granted" before each desktop notification and stopped asking after showing its banner
# three times, so none was ever shown [Verified 2026-12-11 in Teams' code and log]. Asking at document creation gets
# MOD-PERM's answer (granted unless notifications are off in Settings) before the page's own code runs.
NOTIFY_JS = (
    "// ==UserScript==\n// @name m365linux-ask-notifications\n"
    + _matches(ServiceId.TEAMS, ServiceId.OUTLOOK)
    + "// @run-at document-start\n// ==/UserScript==\n"
    + 'if (window.Notification && Notification.permission === "default") Notification.requestPermission();\n'
)

CELL_CURSOR_NAME = "m365linux-cell-cursor"
# Qt WebEngine 6.12 draws CSS "cursor: cell" as a solid yellow square (its built-in image fails to load); every other
# cursor is fine [Verified 2026-12-22 with a hover test]. Excel's grid asks for it, so a cell under the pointer gets the
# look-alike "crosshair" instead. Any page and frame: Excel's grid is a frame on officeapps.live.com. Own world.
CELL_CURSOR_JS = (
    "// ==UserScript==\n// @name m365linux-cell-cursor\n// @run-at document-start\n// ==/UserScript==\n"
    + """(() => {
  const ours = new WeakSet();
  addEventListener("pointermove", (e) => {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (ours.has(t) && t.style.cursor === "crosshair") t.style.cursor = "";  // look again: the page may have moved on
    ours.delete(t);
    if (getComputedStyle(t).cursor === "cell") { t.style.cursor = "crosshair"; ours.add(t); }
  }, { capture: true, passive: true });
})();
"""
)


REMINDER_NAME = "m365linux-meeting-reminders"
# Teams web sends nothing before a meeting, and Outlook's own desktop reminders come only by Web Push, which the
# engine lacks [Verified 2026-12-14]. Outlook still opens its Reminders window in the page (setting "Event reminders":
# the Reminders window; 15 minutes before by default), and Outlook is never suspended. This watcher announces that
# window once per showing (a new meeting in it counts; its countdown ticking does not) as a notification with
# REMINDER_TAG, which MOD-NOTIF pops up. Its own world: the page can't see or change it.
# shortcut: finds the window by its English name ("Reminders"); other Outlook languages need their word here.
REMINDER_JS = (
    "// ==UserScript==\n// @name m365linux-meeting-reminders\n"
    + _matches(ServiceId.OUTLOOK)
    + "// @run-at document-start\n// ==/UserScript==\n"
    + """(() => {
  const TAG = "__TAG__";
  const name = (el) => {
    const ids = (el.getAttribute("aria-labelledby") || "").split(/\\s+/).filter(Boolean);
    const by = ids.map((i) => (document.getElementById(i) || {}).textContent || "").join(" ").trim();
    const h = el.querySelector("h1, h2, h3");
    return (el.getAttribute("aria-label") || by || (h ? h.textContent : "")).trim();
  };
  const ticking = /^(in )?\\d+\\s*(min|minutes?|hours?|hrs?|h|m)\\b|^now$|overdue|ago$|^\\d{1,2}[:.]\\d{2}/i;
  let shown = "";
  let timer = 0;
  const check = () => {
    timer = 0;
    const box = [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')]
      .find((el) => /^reminders?\\b/i.test(name(el)));
    if (!box) { shown = ""; return; }
    const buttons = new Set([...box.querySelectorAll("button, [role=button]")].map((b) => b.innerText.trim()));
    const lines = box.innerText.split("\\n").map((l) => l.trim())
      .filter((l) => l && !buttons.has(l) && !/^reminders?$/i.test(l));
    const key = lines.filter((l) => !ticking.test(l)).join("\\n");
    if (!lines.length || key === shown) return;
    shown = key;
    new Notification("Reminder", { body: lines.join(" \u00b7 ").slice(0, 400), tag: TAG });
  };
  new MutationObserver(() => { if (!timer) timer = setTimeout(check, 1000); })
    .observe(document, { childList: true, subtree: true, characterData: true });
})();
""".replace("__TAG__", REMINDER_TAG)
)


class AdBlocker(QWebEngineUrlRequestInterceptor):
    """Every request (scripts, images, frames, XHR) to an ad network is dropped before it leaves the app
    (D-097; owner: "remove ads"). Runs on the GUI thread in Qt 6, so it must stay a set lookup."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.hosts: Counter[str] = Counter()  # --trace only: requests per host (names only), to find trackers

    def interceptRequest(self, info: QWebEngineUrlRequestInfo) -> None:
        host = info.requestUrl().host().rstrip(".").lower()  # "x.doubleclick.net." is the same host
        if trace.isEnabledFor(logging.INFO):
            self.hosts[host] += 1
            if sum(self.hosts.values()) % 25 == 0:
                trace.info("requests by host: %s", ", ".join(f"{h}={n}" for h, n in self.hosts.most_common(25)))
        if cat.is_ad_hostname(host):
            info.block(True)


class _Page(QWebEnginePage):
    """One engine page; engine dialogs and file choosers pass MOD-POLC first (D-067)."""

    def __init__(self, engine: QtEngine, pid: PageId, profile: QWebEngineProfile) -> None:
        super().__init__(profile, engine)
        self.pid = pid
        self._engine = engine

    def _dialog_ok(self) -> bool:
        return self._engine.allow_dialog(self.pid)

    def javaScriptAlert(self, origin: QUrl | str, msg: str, /) -> None:
        if self._dialog_ok():
            super().javaScriptAlert(origin, msg)

    def javaScriptConfirm(self, origin: QUrl | str, msg: str, /) -> bool:
        return self._dialog_ok() and super().javaScriptConfirm(origin, msg)

    def javaScriptPrompt(self, origin: QUrl | str, msg: str, default: str, /) -> tuple[bool, str]:
        if not self._dialog_ok():
            return False, ""
        ok, text = super().javaScriptPrompt(origin, msg, default)
        return bool(ok), str(text)

    def javaScriptConsoleMessage(self, level, message, line, source) -> None:  # type: ignore[no-untyped-def]
        return None  # page content never reaches our logs (NFR-PRIV-04)

    def chooseFiles(self, mode, old, accepted):  # type: ignore[no-untyped-def]
        if not self._dialog_ok():
            return []
        return super().chooseFiles(mode, old, accepted)


class QtEngine(QObject):
    """EnginePort (P-03). Owns the single persistent profile and every page."""

    def __init__(
        self,
        profile_dir: str,
        cache_dir: str,
        staging_dir: str,
        start_time_of: Callable[[int], int | None],
        notifier: Callable[[ServiceId, str, str, str], bool],
        parent: QObject | None = None,
        profile_name: str = PROFILE_NAME,  # one profile per process; tests need distinct names
    ) -> None:
        super().__init__(parent)
        self._staging = staging_dir
        self._start_time_of = start_time_of
        self._notifier = notifier
        self._policy: PolicyPort | None = None
        self._events: EngineEventPort | None = None
        self._next_id = 0
        self._pages: dict[PageId, _Page] = {}
        self._meta: dict[PageId, _Meta] = {}
        self._perms: dict[int, tuple[PageId, QWebEnginePermission]] = {}
        self._screen_tokens: dict[PageId, tuple[str, float]] = {}  # picker choice → one follow-up grant
        self._downloads: dict[int, QWebEngineDownloadRequest] = {}
        self._next_request = 0
        self.webauthn_handler: Callable[[PageId, QWebEngineWebAuthUxRequest], None] | None = None
        # UI picker: (page, request, host, done(chosen)); it calls done(True) BEFORE select*() (Qt asks the
        # follow-up permission synchronously inside select* [Verified]), and exactly one select*/cancel.
        self.media_picker: (
            Callable[[PageId, QWebEngineDesktopMediaRequest, str, Callable[[bool], None]], None] | None
        ) = None
        self.on_page_closing: Callable[[PageId], None] | None = None
        self.on_title: Callable[[ServiceId, str], None] | None = None  # service pages only; "" when closed
        self.profile = self._make_profile(profile_name, profile_dir, cache_dir, staging_dir)

    # ------------------------------------------------------------ FN-WEB-01 profile
    def _make_profile(self, name: str, profile_dir: str, cache_dir: str, staging_dir: str) -> QWebEngineProfile:
        p = QWebEngineProfile(name, self)
        p.setPersistentStoragePath(profile_dir)
        p.setCachePath(os.path.join(cache_dir, "http"))
        p.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        p.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)  # ADR-0010
        p.setDownloadPath(staging_dir)
        p.setSpellCheckEnabled(False)
        # Plain Chrome UA like teams-for-linux: Teams treats "QtWebEngine/x" as an unknown browser.
        p.setHttpUserAgent(re.sub(r" QtWebEngine/\S+", "", p.httpUserAgent()))
        p.setNotificationPresenter(self._present_notification)
        p.downloadRequested.connect(self._on_download)
        W = QWebEngineScript.ScriptWorldId
        for script_name, source, world, frames in (
            (KEEP_ACTIVE_NAME, KEEP_ACTIVE_JS, W.MainWorld, False),  # must replace what Teams' own code reads
            (DEVICES_NAME, DEVICES_JS, W.MainWorld, False),
            (NOTIFY_NAME, NOTIFY_JS, W.ApplicationWorld, False),  # out of the page's reach
            (REMINDER_NAME, REMINDER_JS, W.ApplicationWorld, False),
            (CELL_CURSOR_NAME, CELL_CURSOR_JS, W.ApplicationWorld, True),
        ):
            script = QWebEngineScript()
            script.setName(script_name)
            script.setSourceCode(source)  # its @match lines limit where it runs
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(world)
            script.setRunsOnSubFrames(frames)
            p.scripts().insert(script)
        self._adblock = AdBlocker(self)  # kept referenced: the profile does not own it
        p.setUrlRequestInterceptor(self._adblock)
        s = p.settings()
        A = QWebEngineSettings.WebAttribute
        for attr, on in (
            (A.PluginsEnabled, False),
            (A.LocalContentCanAccessRemoteUrls, False),
            (A.LocalContentCanAccessFileUrls, False),
            (A.AllowRunningInsecureContent, False),
            (A.AllowGeolocationOnInsecureOrigins, False),
            (A.ErrorPageEnabled, False),  # no engine error pages: the app shows its own (FR-F6-05)
            (A.DnsPrefetchEnabled, False),
            (A.HyperlinkAuditingEnabled, False),
            (A.NavigateOnDropEnabled, False),
            (A.JavascriptCanOpenWindows, True),  # sign-in popups; every window still goes through MOD-POLC
            (A.JavascriptCanAccessClipboard, False),
            (A.AllowWindowActivationFromJavaScript, False),
            (A.ScreenCaptureEnabled, False),
            (A.WebRTCPublicInterfacesOnly, True),  # B14: no local IPs, Teams pages turn this off
            (A.PdfViewerEnabled, True),
            (A.FullScreenSupportEnabled, True),
            # On, as in Chrome: without it the wheel scrolls in jumps (owner 2026-12-22: "not smooth"). D-103 had it off
            # for ~4.5x the CPU of a chat update on a machine WITHOUT a GPU; GPU rasterization is on since.
            (A.ScrollAnimatorEnabled, True),
        ):
            s.setAttribute(attr, on)
        return p

    def bind(self, policy: PolicyPort, events: EngineEventPort) -> None:
        self._policy = policy
        self._events = events

    # ------------------------------------------------------------ EnginePort
    def create_page(self, kind: PageKind, service: ServiceId | None, purpose: UtilityPurpose | None = None) -> PageId:
        return self._new_page(kind, service)

    def create_popup_page(self, opener: PageId) -> PageId:
        meta = self._meta.get(opener)
        return self._new_page(PageKind.POPUP, meta.service if meta else None)

    def _new_page(self, kind: PageKind, service: ServiceId | None) -> PageId:
        self._next_id += 1
        pid = self._next_id
        page = _Page(self, pid, self.profile)
        A = QWebEngineSettings.WebAttribute
        teams = service is ServiceId.TEAMS and kind in (PageKind.SERVICE, PageKind.POPUP)
        page.settings().setAttribute(A.WebRTCPublicInterfacesOnly, not teams)
        page.settings().setAttribute(A.ScreenCaptureEnabled, teams)
        page.settings().setAttribute(A.PlaybackRequiresUserGesture, not teams)  # incoming-call ringing (M4)
        if kind in (PageKind.BLANK_CHECK, PageKind.UTILITY):
            page.settings().setAttribute(A.JavascriptCanOpenWindows, False)
            page.settings().setAttribute(A.PdfViewerEnabled, False)
        page.setAudioMuted(kind in (PageKind.BLANK_CHECK, PageKind.UTILITY))
        self._pages[pid] = page
        self._meta[pid] = _Meta(kind, service)
        self._connect(page)
        if kind is PageKind.SERVICE and service is not None:
            page.titleChanged.connect(lambda t, s=service: self._title(s, t))
        return pid

    def _title(self, service: ServiceId, title: str) -> None:
        if self.on_title is not None:
            try:
                self.on_title(service, title)
            except Exception:
                log.exception("title handler failed")

    def _connect(self, page: _Page) -> None:
        pid = page.pid
        page.navigationRequested.connect(lambda r: self._on_navigation(pid, r))
        page.newWindowRequested.connect(lambda r: self._on_new_window(pid, r))
        page.permissionRequested.connect(lambda p: self._on_permission(pid, p))
        page.desktopMediaRequested.connect(lambda r: self._on_desktop_media(pid, r))
        page.certificateError.connect(lambda e: self._on_certificate(pid, e))
        page.loadingChanged.connect(lambda i: self._on_loading(pid, i))
        page.urlChanged.connect(lambda u: self._on_url_changed(pid, u))
        page.renderProcessPidChanged.connect(lambda p: self._on_renderer(pid, p))
        page.renderProcessTerminated.connect(lambda st, code: self._on_renderer_gone(pid, st))
        page.windowCloseRequested.connect(lambda: self._event(lambda ev: ev.page_closed(pid)))
        page.webAuthUxRequested.connect(lambda r: self._on_webauthn(pid, r))
        page.fullScreenRequested.connect(lambda r: self._on_fullscreen(pid, r))
        page.fileSystemAccessRequested.connect(self._on_fs_access)
        page.registerProtocolHandlerRequested.connect(lambda r: r.reject())
        page.authenticationRequired.connect(lambda url, auth: None)  # no HTTP auth: unanswered → cancelled
        page.proxyAuthenticationRequired.connect(lambda url, auth, host: None)

    def load(self, page: PageId, url: str) -> None:
        p, meta = self._pages.get(page), self._meta.get(page)
        if p is None or meta is None:
            raise ValueError("unknown_page")
        meta.own_load = url
        p.load(QUrl(url, QUrl.ParsingMode.StrictMode))

    def set_lifecycle(self, page: PageId, discarded: bool) -> None:
        p, meta = self._pages.get(page), self._meta.get(page)
        if p is not None:
            LS = QWebEnginePage.LifecycleState
            # Word/Excel are frozen, not discarded: a discarded page reloads from scratch on return,
            # which felt slow; frozen keeps its memory but uses no CPU and comes back instantly (ADR-0016).
            idle = LS.Frozen if meta is not None and meta.service in _FREEZE_ONLY else LS.Discarded
            p.setLifecycleState(idle if discarded else LS.Active)

    def close_page(self, page: PageId) -> None:
        p = self._pages.pop(page, None)
        meta = self._meta.pop(page, None)
        if meta is not None and meta.kind is PageKind.SERVICE and meta.service is not None:
            self._title(meta.service, "")  # a closed page has no unread messages to show
        for rid, (owner, perm) in list(self._perms.items()):
            if owner == page:
                self._perms.pop(rid, None)
                perm.deny()
        self._screen_tokens.pop(page, None)
        if p is None:
            return
        if self.on_page_closing is not None:
            try:
                self.on_page_closing(page)  # the UI detaches its views first
            except Exception:
                log.exception("view detach failed")
        p.deleteLater()

    def answer_permission(self, page: PageId, request_id: int, grant: bool) -> None:
        held = self._perms.pop(request_id, None)
        if held is not None and held[0] == page:
            held[1].grant() if grant else held[1].deny()

    def cancel_download(self, request_id: int) -> None:
        d = self._downloads.pop(request_id, None)
        if d is not None:
            d.cancel()

    def download(self, page: PageId, url: str) -> None:
        p = self._pages.get(page)
        if p is None:
            raise ValueError("unknown_page")
        p.download(QUrl(url, QUrl.ParsingMode.StrictMode))  # through _on_download: admitted, staged, then asked

    def engine_version(self) -> str:
        v: object = qWebEngineVersion()  # str at run time; the stub says bytes
        return v if isinstance(v, str) else bytes(v).decode("ascii", "replace")  # type: ignore[call-overload]

    def shutdown(self) -> None:
        """Delete every page before the profile (Qt warns and may misbehave otherwise [Verified])."""
        for pid in list(self._pages):
            page = self._pages.pop(pid)
            self._meta.pop(pid, None)
            if self.on_page_closing is not None:
                try:
                    self.on_page_closing(pid)
                except Exception:
                    log.exception("view detach failed")
            shiboken6.delete(page)
        shiboken6.delete(self.profile)

    # ------------------------------------------------------------ for the UI (direct adapter link)
    def qpage(self, page: PageId) -> QWebEnginePage | None:
        return self._pages.get(page)

    def allow_dialog(self, page: PageId) -> bool:
        try:
            return self._policy is not None and self._policy.allow_engine_dialog(page)
        except Exception:
            return False

    # ------------------------------------------------------------ helpers
    def _event(self, fn: Callable[[EngineEventPort], None]) -> None:
        if self._events is None:
            return
        try:
            fn(self._events)
        except Exception:
            log.exception("engine event handler failed")

    def _rid(self) -> int:
        self._next_request += 1
        return self._next_request

    # ------------------------------------------------------------ FN-WEB-02 navigation [sync]
    def _on_navigation(self, page: PageId, req: QWebEngineNavigationRequest) -> None:
        try:
            meta = self._meta[page]
            if self._policy is None:
                raise RuntimeError("unbound")
            url = url_text(req.url())
            main = req.isMainFrame()
            typ = _NAV_TYPES.get(req.navigationType(), NavType.OTHER)
            if typ is NavType.TYPED:
                # Only our own load() is TYPED (D-078 item 4); anything else claiming it is OTHER.
                typ = NavType.TYPED if main and meta.own_load is not None else NavType.OTHER
                if main:
                    meta.own_load = None
            # Qt marks our own load() as user-initiated [Verified 2026-11-28]; a TYPED load is never a click.
            user = bool(req.isUserInitiated()) and typ is not NavType.TYPED
            ev = NavigationEvent(url, FrameKind.MAIN if main else FrameKind.SUB, typ, user)
            decision = self._policy.decide_navigation(page, ev)
            if trace.isEnabledFor(logging.INFO):
                trace.info("nav page=%s %s %s %s user=%s -> %s %s", page, meta.kind.name, "main" if main else "sub",
                           typ.name, user, decision.name, trace_url(req.url()))  # fmt: skip
            if decision is NavDecisionKind.ALLOW:
                if main:
                    meta.allowed = [*meta.allowed, url][-_RECENT_ALLOWED:]
                req.accept()
            else:
                req.reject()
        except Exception:
            log.exception("navigation handler failed")
            req.reject()

    # ------------------------------------------------------------ FN-WEB-03 new windows [sync]
    def _on_new_window(self, page: PageId, req: QWebEngineNewWindowRequest) -> None:
        try:
            if self._policy is None:
                return
            ev = NewWindowEvent(url_text(req.requestedUrl()), bool(req.isUserInitiated()))
            kind = self._policy.decide_new_window(page, ev)
            if trace.isEnabledFor(logging.INFO):
                trace.info("window page=%s user=%s -> %s %s", page, ev.user_initiated, kind.name,
                           trace_url(req.requestedUrl()))  # fmt: skip
            if kind is WindowDecisionKind.OPEN_POPUP:
                new = self._policy.open_popup(page)
                target = self._pages.get(new) if new is not None else None
                if target is not None:
                    req.openIn(target)
            # Not opened = no window (every other decision is executed by MOD-POLC follow-ups).
        except Exception:
            log.exception("new-window handler failed")

    # ------------------------------------------------------------ FN-WEB-04 permissions [sync]
    def _on_permission(self, page: PageId, perm: QWebEnginePermission) -> None:
        try:
            if self._policy is None:
                raise RuntimeError("unbound")
            ptypes = _PERMS.get(perm.permissionType(), (PermissionType.OTHER,))
            origin = origin_text(perm.origin())
            if ptypes == (PermissionType.SCREEN,):
                # Only right after the user picked a screen for this page and origin (D-084), once.
                token = self._screen_tokens.pop(page, None)
                fresh = token is not None and token[0] == origin and time.monotonic() - token[1] <= SCREEN_TOKEN_S
                trace.info("screen page=%s %s %s picked=%s -> %s", page, origin, perm.permissionType().name,
                           token[0] if token else None, "GRANT" if fresh else "DENY")  # fmt: skip
                perm.grant() if fresh else perm.deny()
                return
            rid = self._rid()
            decisions = [self._policy.decide_permission(page, rid, origin, pt) for pt in ptypes]
            trace.info("permission page=%s %s %s -> %s", page, origin, [p.value for p in ptypes],
                       [d.name for d in decisions])  # fmt: skip
            if PermDecisionKind.DENY in decisions:
                perm.deny()
                if PermDecisionKind.ASK in decisions:  # a half-asked question must not linger
                    self._policy.withdraw_ask(rid)
            elif all(d is PermDecisionKind.GRANT for d in decisions):
                perm.grant()
            else:
                self._perms[rid] = (page, perm)  # answered later via answer_permission
        except Exception:
            log.exception("permission handler failed")
            perm.deny()

    def _on_desktop_media(self, page: PageId, req: QWebEngineDesktopMediaRequest) -> None:
        try:
            if self._policy is None:
                raise RuntimeError("unbound")
            p = self._pages.get(page)
            if p is None or self.media_picker is None:
                req.cancel()
                return
            origin = origin_text(p.url())
            if self._policy.decide_screen_share(page, origin) is PermDecisionKind.DENY:
                req.cancel()
                return
            policy = self._policy

            def done(chosen: bool) -> None:
                if chosen and page in self._pages:
                    self._screen_tokens[page] = (origin, time.monotonic())
                policy.screen_share_answered(page, origin, chosen)

            self.media_picker(page, req, p.url().host(), done)  # the picker is the question (D-084)
        except Exception:
            log.exception("desktop media handler failed")
            req.cancel()

    # ------------------------------------------------------------ FN-WEB-05 certificates [sync]
    def _on_certificate(self, page: PageId, err: QWebEngineCertificateError) -> None:
        try:
            if self._policy is not None:
                self._policy.decide_certificate(page, err.url().host(), err.isMainFrame())  # always False (FR-F7-31)
        except Exception:
            log.exception("certificate handler failed")
        err.rejectCertificate()

    # ------------------------------------------------------------ FN-WEB-06 loads and commits
    def _on_loading(self, page: PageId, info: QWebEngineLoadingInfo) -> None:
        S = QWebEngineLoadingInfo.LoadStatus
        status = info.status()
        p = self._pages.get(page)
        if p is not None and status in (S.LoadSucceededStatus, S.LoadFailedStatus):
            # about:blank never emits renderProcessPidChanged [Verified 2026-11-28]; the pid is set by now.
            self._on_renderer(page, p.renderProcessPid())
        if status is S.LoadSucceededStatus:
            self._event(lambda ev: ev.load_finished(page, LoadResult.OK))
        elif status is S.LoadFailedStatus:
            if trace.isEnabledFor(logging.INFO):
                trace.info("load-failed page=%s code=%s %s", page, info.errorCode(), trace_url(info.url()))
        if status is S.LoadFailedStatus and info.errorCode() != _ERR_ABORTED:
            D = QWebEngineLoadingInfo.ErrorDomain
            net = info.errorDomain() in (D.ConnectionErrorDomain, D.DnsErrorDomain)
            result = LoadResult.NETWORK_ERROR if net else LoadResult.OTHER_ERROR
            self._event(lambda ev: ev.load_finished(page, result))

    def _on_url_changed(self, page: PageId, url: QUrl) -> None:
        """Commit: an ALLOWed main-frame URL, or a same-origin change (history.pushState)."""
        meta = self._meta.get(page)
        if meta is None:
            return
        text = url_text(url)
        origin = origin_text(url)
        if text in meta.allowed or (meta.committed_origin is not None and origin == meta.committed_origin):
            meta.committed_origin = origin
            self._event(lambda ev: ev.page_committed(page, CommitEvent(text, FrameKind.MAIN)))
        elif text and text != "about:blank":  # about:blank loads emit no navigation request [Verified]
            log.warning("URL change without an allowed navigation ignored")

    def _on_renderer(self, page: PageId, pid: int) -> None:
        meta = self._meta.get(page)
        if pid <= 0 or meta is None or meta.reported_pid == pid:
            return
        meta.reported_pid = pid
        start = self._start_time_of(pid) or 0
        self._event(lambda ev: ev.renderer_started(page, pid, start))

    def _on_renderer_gone(self, page: PageId, status: QWebEnginePage.RenderProcessTerminationStatus) -> None:
        if status is not QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            self._event(lambda ev: ev.load_finished(page, LoadResult.OTHER_ERROR))

    # ------------------------------------------------------------ FN-WEB-07 security keys
    def _on_webauthn(self, page: PageId, req: QWebEngineWebAuthUxRequest) -> None:
        self._event(lambda ev: ev.security_key_prompt(True))
        # Same gate as every other engine dialog: only a shown service page or a sign-in popup may ask for
        # the security key; a hidden or helper page can't pop a PIN dialog (security review).
        if self.webauthn_handler is None or not self.allow_dialog(page):
            req.cancel()
            return
        try:
            self.webauthn_handler(page, req)
        except Exception:
            log.exception("security key dialog failed")
            req.cancel()

    def _on_fullscreen(self, page: PageId, req: QWebEngineFullScreenRequest) -> None:
        meta = self._meta.get(page)
        if meta is not None and meta.kind is PageKind.SERVICE and (not req.toggleOn() or self.allow_dialog(page)):
            req.accept()
        else:
            req.reject()

    @staticmethod
    def _on_fs_access(req: QWebEngineFileSystemAccessRequest) -> None:
        req.reject()

    # ------------------------------------------------------------ FN-WEB-08 downloads [sync]
    def _on_download(self, d: QWebEngineDownloadRequest) -> None:
        rid = int(d.id())
        try:
            owner = d.page()
            page = owner.pid if isinstance(owner, _Page) else -1
            if self._policy is None or not self._policy.admit_download(page, rid):
                d.cancel()
                return
            folder = os.path.join(self._staging, str(rid))
            os.makedirs(folder, mode=0o700, exist_ok=False)  # fresh folder per request (D-067)
            d.setDownloadDirectory(folder)
            d.setDownloadFileName("download")  # the suggested name is untrusted; MOD-DL cleans it
            self._downloads[rid] = d
            d.stateChanged.connect(lambda st: self._on_download_state(rid, d, folder, st))
            d.accept()
        except Exception:
            log.exception("download handler failed")
            d.cancel()

    def _on_download_state(
        self, rid: int, d: QWebEngineDownloadRequest, folder: str, st: QWebEngineDownloadRequest.DownloadState
    ) -> None:
        S = QWebEngineDownloadRequest.DownloadState
        if st is S.DownloadCompleted:
            self._downloads.pop(rid, None)
            path = os.path.join(folder, "download")
            name = d.suggestedFileName()
            self._event(lambda ev: ev.download_staged(rid, path, name))
        elif st in (S.DownloadCancelled, S.DownloadInterrupted):
            self._downloads.pop(rid, None)
            shutil.rmtree(folder, ignore_errors=True)
            self._event(lambda ev: ev.download_failed(rid))

    # ------------------------------------------------------------ notifications (MOD-NOTIF)
    def _present_notification(self, n: QWebEngineNotification) -> None:
        try:
            svc = cat.service_for_url(parse_url(origin_text(n.origin()) + "/"), None)
            if svc is not None and self._notifier(svc, n.title(), n.message(), n.tag()):
                n.show()
        except Exception:
            log.warning("notification dropped")
