"""MOD-POLC — policy coordinator (FN-POLC-01…11; D-067, D-068 B4).

Implements PolicyPort (P-01, [sync]) and EngineEventPort (P-02). It is the single creator and
registrar of pages and owns all NavState instances.

Synchronous rule (03 §2.3): inside [sync] methods the only port call is ``ClockPort.schedule``.
Everything else (audit, dialogs, browser, loads) runs in scheduled follow-ups, which re-check that
the page is still registered.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from m365linux.app.ports import (
    AuditPort,
    BrowserPort,
    ClockPort,
    DialogPort,
    DownloadSink,
    EnginePort,
    PageOwner,
    ViewPort,
    WorkspaceHooks,
)
from m365linux.app.types import PageId, PlatformCaps
from m365linux.domain import nav, perm
from m365linux.domain.audev import intent, stamp
from m365linux.domain.msg import message
from m365linux.domain.types import (
    AuditIntent,
    AuditType,
    CommitEvent,
    LoadResult,
    MailFields,
    MessageKey,
    NavContext,
    NavDecisionKind,
    NavigationEvent,
    NavResult,
    NavState,
    NewWindowEvent,
    NormalizedUrl,
    OrgHosts,
    Origin,
    PageKind,
    PermDecisionKind,
    PermissionRequest,
    PermissionType,
    PopupPhase,
    RememberedPermissions,
    ServiceId,
    UtilityPurpose,
    WindowDecisionKind,
)
from m365linux.domain.url import parse_origin, parse_url, serialise

log = logging.getLogger(__name__)

CERT_MESSAGE_INTERVAL_S = 60.0
DENY_COOLDOWN_S = 10.0


@dataclass
class _Page:
    kind: PageKind
    owner: PageOwner
    state: NavState
    service: ServiceId | None = None
    opener: PageId | None = None
    popups: set[PageId] = field(default_factory=set)


def _download_helper(p: _Page) -> bool:
    """ADR-0018: the hidden page that fetches a file of the organisation for the right-click Download."""
    return p.kind is PageKind.UTILITY and p.state.purpose is UtilityPurpose.DOWNLOAD


@dataclass
class _Ask:
    request_id: int
    page: PageId
    origin: Origin
    ptypes: set[PermissionType]
    shown: bool = False


class PolicyCoordinator:
    def __init__(
        self,
        engine: EnginePort,
        view: ViewPort,
        dialogs: DialogPort,
        audit: AuditPort,
        browser: BrowserPort,
        clock: ClockPort,
    ) -> None:
        self._engine = engine
        self._view = view
        self._dialogs = dialogs
        self._audit = audit
        self._browser = browser
        self._clock = clock
        self._pages: dict[PageId, _Page] = {}
        self._pending_popups: dict[PageId, NavState] = {}
        self._hooks: WorkspaceHooks | None = None
        self._downloads: DownloadSink | None = None
        self._org: OrgHosts | None = None
        self._office_in_app = True
        self._remembered = RememberedPermissions()
        self._on_remembered_changed: Callable[[RememberedPermissions], None] | None = None
        self._session_denials: dict[tuple[Origin, PermissionType], int] = {}
        self._last_deny: dict[tuple[PageId, Origin, PermissionType], float] = {}
        self._asks: dict[int, _Ask] = {}
        self._ask_queue: list[int] = []
        self._admitted: dict[int, PageId] = {}  # request id → page that started it
        self._cert_msg_at: dict[ServiceId | None, float] = {}
        self._caps = PlatformCaps("other", screenshare=False, screenshare_reason="unknown")
        self._notifications = True
        self._frozen = False

    # ------------------------------------------------------------ wiring / context
    def set_hooks(self, hooks: WorkspaceHooks) -> None:
        self._hooks = hooks

    def set_downloads(self, sink: DownloadSink) -> None:
        self._downloads = sink

    def set_context(self, org: OrgHosts | None, office_in_app: bool, notifications: bool = True) -> None:
        self._org = org
        self._office_in_app = office_in_app
        self._notifications = notifications  # FN-WSC-06: off → Teams/Outlook notifications DENY

    def set_remembered(
        self, r: RememberedPermissions, on_change: Callable[[RememberedPermissions], None] | None = None
    ) -> None:
        self._remembered = r
        if on_change is not None:
            self._on_remembered_changed = on_change

    @property
    def remembered(self) -> RememberedPermissions:
        return self._remembered

    def set_caps(self, caps: PlatformCaps) -> None:
        self._caps = caps

    def _ctx(self) -> NavContext:
        return NavContext(self._org, self._office_in_app, self._clock.monotonic())

    # ------------------------------------------------------------ helpers
    def _later(self, fn: Callable[[], None]) -> None:
        def run() -> None:
            try:
                fn()
            except Exception:
                log.exception("follow-up failed")

        self._clock.schedule(0.0, run)

    def _write_audit(self, intents: tuple[AuditIntent, ...] | list[AuditIntent]) -> None:
        now = self._clock.now_utc()
        hidden = frozenset({self._org.site_host, self._org.my_host}) if self._org else frozenset()
        for it in intents:
            try:
                self._audit.write(stamp(it, now, hidden))
            except Exception:
                log.warning("audit write failed")

    def _audit_later(self, intents: tuple[AuditIntent, ...]) -> None:
        if intents:
            self._later(lambda: self._write_audit(intents))

    # ------------------------------------------------------------ FN-POLC-01 pages
    def create_page(
        self,
        kind: PageKind,
        owner: PageOwner,
        service: ServiceId | None = None,
        purpose: UtilityPurpose | None = None,
    ) -> PageId:
        """Single creator of pages (D-067). Only the sign-out page may be created while frozen."""
        if self._frozen and purpose is not UtilityPurpose.SIGN_OUT:
            raise RuntimeError("frozen")
        if (kind is PageKind.SERVICE) != (service is not None) or (kind is PageKind.UTILITY) != (purpose is not None):
            raise ValueError("bad_page_spec")
        if kind is PageKind.POPUP:
            raise ValueError("popups_via_open_popup")
        state = nav.new_page_state(kind, service if kind is PageKind.SERVICE else None, purpose=purpose)
        page = self._engine.create_page(kind, service, purpose)
        self.register_page(page, kind, owner, service=service, state=state)
        return page

    def register_page(
        self,
        page: PageId,
        kind: PageKind,
        owner: PageOwner,
        service: ServiceId | None = None,
        purpose: UtilityPurpose | None = None,
        opener: PageId | None = None,
        state: NavState | None = None,
    ) -> None:
        if page in self._pages:
            raise ValueError("duplicate_page")
        if kind is PageKind.POPUP and (opener is None or opener not in self._pages):
            raise ValueError("unknown_opener")
        if state is None:
            opener_service = self._pages[opener].service if opener is not None else None
            state = nav.new_page_state(
                kind,
                service if kind is PageKind.SERVICE else None,
                opener=opener_service if kind is PageKind.POPUP else None,
                purpose=purpose,
            )
        self._pages[page] = _Page(kind, owner, state, service, opener)
        if kind is PageKind.POPUP and opener is not None:
            self._pages[opener].popups.add(page)
            self._clock.schedule(nav.POPUP_BLANK_TIMEOUT_S, lambda: self._popup_timeout(page))

    def _popup_timeout(self, page: PageId) -> None:
        p = self._pages.get(page)
        if p is None or p.kind is not PageKind.POPUP:
            return
        close, intents = nav.popup_timeout(p.state, nav.POPUP_BLANK_TIMEOUT_S)
        if close:
            self._write_audit(intents)
            self.close_page(page)

    def kind_of(self, page: PageId) -> PageKind | None:
        p = self._pages.get(page)
        return p.kind if p else None

    def service_of(self, page: PageId) -> ServiceId | None:
        p = self._pages.get(page)
        return p.service if p else None

    def popups_of(self, page: PageId) -> frozenset[PageId]:
        p = self._pages.get(page)
        return frozenset(p.popups) if p else frozenset()

    # ------------------------------------------------------------ FN-POLC-02 navigation [sync]
    def decide_navigation(self, page: PageId, ev: NavigationEvent) -> NavDecisionKind:
        try:
            p = self._pages.get(page)
            if p is None or (self._frozen and p.kind is not PageKind.UTILITY):
                return NavDecisionKind.BLOCK
            r = nav.decide_navigation(ev, p.state, self._ctx())
            p.state = r.state
            self._follow_up_nav(page, p, r)
            return r.decision.kind
        except Exception:
            self._audit_later((intent(AuditType.NAV_BLOCKED, None, None),))
            return NavDecisionKind.BLOCK

    def _follow_up_nav(self, page: PageId, p: _Page, r: NavResult) -> None:
        kind = r.decision.kind
        audit = tuple(a for a in r.audit if a.etype is not AuditType.LINK_TO_BROWSER)
        self._audit_later(audit)
        if kind is NavDecisionKind.OPEN_IN_BROWSER and r.decision.url:
            url = r.decision.url
            link_audit = tuple(a for a in r.audit if a.etype is AuditType.LINK_TO_BROWSER)
            self._later(lambda: self._open_browser(url, link_audit))
        elif kind in (NavDecisionKind.OPEN_IN_SERVICE, NavDecisionKind.COMPOSE_MAIL) and r.decision.target_service:
            target = r.decision.target_service
            dest = r.parsed if kind is NavDecisionKind.OPEN_IN_SERVICE else None
            mail = r.decision.mail
            self._later(lambda: self._open_in_service(page, target, dest, mail))
        elif kind is NavDecisionKind.SIGN_OUT:
            self._later(lambda: self._sign_out(page))
        if r.org_candidate is not None:
            cand = r.org_candidate
            self._later(lambda: self._route(page, lambda o: o.on_org_candidate(page, cand)))

    def _open_browser(self, url: str, link_audit: tuple[AuditIntent, ...]) -> None:
        ok = False
        try:
            ok = self._browser.open(url)
        except Exception:
            ok = False
        if ok:
            self._write_audit(link_audit)
        else:
            self._view.show_message(message(MessageKey.BROWSER_FAILED))

    def _open_in_service(self, page: PageId, target: ServiceId, url: NormalizedUrl | None, mail: object) -> None:
        if page not in self._pages or self._hooks is None or self._frozen:
            return
        self._hooks.open_in_service(target, url, mail if isinstance(mail, MailFields) else None)

    def _sign_out(self, page: PageId) -> None:
        """A service page asked to sign out (FN-POLC-02). The page's logout never loads; the app's full sign-out
        (with the local wipe) runs only after the user confirms: content inside the page, e.g. a frame sending the
        whole page to the logout address, can trigger this too (security review 2026-11-30)."""
        if page not in self._pages or self._hooks is None or self._frozen:
            return
        hooks = self._hooks

        def answered(yes: bool) -> None:
            if yes and not self._frozen:
                hooks.sign_out()

        self._dialogs.confirm_sign_out(answered)

    def _route(self, page: PageId, fn: Callable[[PageOwner], None]) -> None:
        p = self._pages.get(page)
        if p is not None:
            fn(p.owner)

    # ------------------------------------------------------------ FN-POLC-03 new window [sync]
    def decide_new_window(self, page: PageId, ev: NewWindowEvent) -> WindowDecisionKind:
        try:
            p = self._pages.get(page)
            if p is None or self._frozen:
                return WindowDecisionKind.BLOCK
            self._pending_popups.pop(page, None)  # a newer request replaces any unused popup state
            r = nav.decide_new_window(ev, p.state, self._ctx())
            self._audit_later(tuple(a for a in r.audit if a.etype is not AuditType.LINK_TO_BROWSER))
            if r.kind is WindowDecisionKind.OPEN_POPUP and r.popup_state is not None:
                self._pending_popups[page] = r.popup_state
            elif r.kind is WindowDecisionKind.OPEN_IN_BROWSER and r.url:
                url = r.url
                link_audit = tuple(a for a in r.audit if a.etype is AuditType.LINK_TO_BROWSER)
                self._later(lambda: self._open_browser(url, link_audit))
            elif r.kind in (WindowDecisionKind.OPEN_IN_SERVICE, WindowDecisionKind.COMPOSE_MAIL) and r.target_service:
                target = r.target_service
                dest = parse_url(r.url) if r.url else None
                mail = r.mail
                self._later(lambda: self._open_in_service(page, target, dest, mail))
            return r.kind
        except Exception:
            self._pending_popups.pop(page, None)
            return WindowDecisionKind.BLOCK

    def open_popup(self, opener: PageId) -> PageId | None:
        """Called by MOD-WEB right after OPEN_POPUP: create and register the popup page (D-067)."""
        state = self._pending_popups.pop(opener, None)
        p = self._pages.get(opener)
        if state is None or p is None or self._frozen:
            return None
        page = self._engine.create_popup_page(opener)
        self.register_page(page, PageKind.POPUP, p.owner, opener=opener, state=state)
        return page

    # ------------------------------------------------------------ FN-POLC-04 permissions [sync]
    def decide_permission(self, page: PageId, request_id: int, origin: str, ptype: PermissionType) -> PermDecisionKind:
        try:
            return self._decide_permission(page, request_id, origin, ptype)
        except Exception:
            return PermDecisionKind.DENY

    def _decide_permission(self, page: PageId, request_id: int, origin: str, ptype: PermissionType) -> PermDecisionKind:
        p = self._pages.get(page)
        if p is None or p.kind is not PageKind.SERVICE or self._frozen:
            return PermDecisionKind.DENY
        o = parse_origin(origin)
        if ptype is PermissionType.NOTIFICATIONS and not self._notifications:
            return PermDecisionKind.DENY
        if ptype is PermissionType.SCREEN and not self._caps.screenshare:
            self._later(lambda: self._view.show_message(message(MessageKey.SCREENSHARE_UNAVAILABLE)))
            return PermDecisionKind.DENY
        hidden = self._hooks is None or not self._hooks.is_shown(page)
        req = PermissionRequest(o, ptype, hidden)
        r = perm.decide_permission(req, self._remembered, self._session_denials)
        if r.kind is not PermDecisionKind.ASK:
            self._audit_later(r.audit)
            return r.kind
        # Ask registry (D-065 B3, D-068 B4)
        last = self._last_deny.get((page, o, ptype))
        if last is not None and self._clock.monotonic() - last < DENY_COOLDOWN_S:
            return PermDecisionKind.DENY
        existing = self._asks.get(request_id)
        if existing is not None:
            if (
                not existing.shown
                and existing.page == page
                and existing.origin == o
                and ptype in (PermissionType.MIC, PermissionType.CAMERA)
            ):
                existing.ptypes.add(ptype)  # merge mic + camera into one question
                return PermDecisionKind.ASK
            return PermDecisionKind.DENY
        if any(a.page == page and a.origin == o and ptype in a.ptypes for a in self._asks.values()):
            return PermDecisionKind.DENY  # duplicate
        self._asks[request_id] = _Ask(request_id, page, o, {ptype})
        self._ask_queue.append(request_id)
        self._later(self._show_next_ask)
        return PermDecisionKind.ASK

    def withdraw_ask(self, request_id: int) -> None:
        """[sync] The engine request was already denied (e.g. camera denied, mic would ask): drop the question."""
        ask = self._asks.get(request_id)
        if ask is not None and not ask.shown:
            self._asks.pop(request_id, None)
            if request_id in self._ask_queue:
                self._ask_queue.remove(request_id)

    # ------------------------------------------------------------ screen sharing [sync] (D-084)
    def decide_screen_share(self, page: PageId, origin: str) -> PermDecisionKind:
        """May the picker open? ASK = show the picker (the picker is the question; nothing is queued)."""
        try:
            p = self._pages.get(page)
            if p is None or p.kind is not PageKind.SERVICE or self._frozen:
                return PermDecisionKind.DENY
            if not self._caps.screenshare:
                self._later(lambda: self._view.show_message(message(MessageKey.SCREENSHARE_UNAVAILABLE)))
                return PermDecisionKind.DENY
            o = parse_origin(origin)
            hidden = self._hooks is None or not self._hooks.is_shown(page)
            r = perm.decide_permission(PermissionRequest(o, PermissionType.SCREEN, hidden), self._remembered,
                                       self._session_denials)  # fmt: skip
            if r.kind is PermDecisionKind.DENY:
                self._audit_later(r.audit)
            return r.kind
        except Exception:
            return PermDecisionKind.DENY

    def screen_share_answered(self, page: PageId, origin: str, chosen: bool) -> None:
        """The picker closed: audit it; a cancel counts as a session denial (D-068 B4). Never remembered."""
        try:
            req = PermissionRequest(parse_origin(origin), PermissionType.SCREEN)
        except Exception:
            return
        _, intents = perm.record_answer(req, chosen, False, self._remembered)
        if not chosen:
            self._session_denials = perm.record_session_denial(self._session_denials, req)
        self._write_audit(intents)

    def _show_next_ask(self) -> None:
        if any(a.shown for a in self._asks.values()):
            return  # one question at a time, app-wide (D-068 B4)
        while self._ask_queue:
            rid = self._ask_queue[0]
            ask = self._asks.get(rid)
            if ask is None or ask.page not in self._pages:
                self._ask_queue.pop(0)
                continue
            ask.shown = True
            service = self._pages[ask.page].service or ServiceId.TEAMS
            self._dialogs.ask_permission(
                service,
                frozenset(ask.ptypes),
                ask.origin.host,
                self._answer_cb(rid),
            )
            return

    def _answer_cb(self, rid: int) -> Callable[[bool, bool], None]:
        def cb(grant: bool, remember: bool) -> None:
            self._answer(rid, grant, remember)

        return cb

    def _answer(self, request_id: int, grant: bool, remember: bool) -> None:
        ask = self._asks.pop(request_id, None)
        if request_id in self._ask_queue:
            self._ask_queue.remove(request_id)
        if ask is None:
            return
        if ask.page in self._pages:
            intents: list[AuditIntent] = []
            for pt in sorted(ask.ptypes, key=lambda x: x.value):
                req = PermissionRequest(ask.origin, pt)
                self._remembered, a = perm.record_answer(req, grant, remember, self._remembered)
                intents += a
                if not grant:
                    self._session_denials = perm.record_session_denial(self._session_denials, req)
                    self._last_deny[(ask.page, ask.origin, pt)] = self._clock.monotonic()
            if remember and self._on_remembered_changed is not None:
                self._on_remembered_changed(self._remembered)
            self._engine.answer_permission(ask.page, request_id, grant)
            self._write_audit(intents)
        self._show_next_ask()

    def _deny_asks_for(self, page: PageId, origin_host: str | None = None) -> None:
        for rid, ask in list(self._asks.items()):
            if ask.page == page and (origin_host is None or ask.origin.host != origin_host):
                self._asks.pop(rid, None)
                if rid in self._ask_queue:
                    self._ask_queue.remove(rid)
                if page in self._pages:
                    self._engine.answer_permission(page, rid, False)
                if ask.shown:
                    self._dialogs.dismiss_all()
        self._show_next_ask()

    # ------------------------------------------------------------ FN-POLC-05 certificate [sync]
    def decide_certificate(self, page: PageId, host: str, main_frame: bool = True) -> bool:
        """Always refused and audited. The message only for the page itself: a background request of the page
        (Office's network probe to config.fp.measure.office.com) fails unseen, as it does in Chrome (2026-12-22)."""
        try:
            p = self._pages.get(page)
            svc = p.service if p else None
            now = self._clock.monotonic()
            last = self._cert_msg_at.get(svc)
            show = main_frame and (last is None or now - last >= CERT_MESSAGE_INTERVAL_S)
            if show:
                self._cert_msg_at[svc] = now
            safe_host = host if len(host) <= 253 else host[:253]
            it = AuditIntent(AuditType.CERT_ERROR, svc, "https", safe_host)
            self._audit_later((it,))
            if show:
                self._later(lambda: self._view.show_message(message(MessageKey.CERT_ERROR, host=safe_host)))
        except Exception:
            log.warning("certificate handler error")
        return False

    # ------------------------------------------------------------ FN-POLC-06 downloads [sync]
    def admit_download(self, page: PageId, request_id: int) -> bool:
        try:
            p = self._pages.get(page)
            ok = p is not None and p.kind is PageKind.SERVICE and not self._frozen
            ok = ok and p is not None and p.service is not None
            ok = ok or (p is not None and not self._frozen and _download_helper(p))  # ADR-0018
            if ok:
                self._admitted[request_id] = page
                return True
            svc = p.service if p else None
            self._audit_later((intent(AuditType.DOWNLOAD_REFUSED, svc, None),))
            return False
        except Exception:
            return False

    # ------------------------------------------------------------ engine dialogs [sync] (D-067)
    def allow_engine_dialog(self, page: PageId) -> bool:
        """alert/confirm/prompt/HTTP auth: only on visible SERVICE or shown POPUP pages."""
        try:
            p = self._pages.get(page)
            if p is None or self._frozen:
                return False
            if p.kind is PageKind.POPUP:
                return p.state.popup_phase is PopupPhase.SIGNIN_COMMITTED
            ok = p.kind is PageKind.SERVICE and self._hooks is not None and self._hooks.is_shown(page)
            if not ok:
                self._audit_later((AuditIntent(AuditType.ENGINE_DIALOG_DENIED, p.service),))
            return ok
        except Exception:
            return False

    # ------------------------------------------------------------ FN-POLC-07 commits (P-02)
    def page_committed(self, page: PageId, ev: CommitEvent) -> None:
        p = self._pages.get(page)
        if p is None:
            return
        try:
            before = p.state.popup_phase
            p.state, obs = nav.observe_commit(p.state, ev)
            url = parse_url(ev.url)
        except Exception:
            log.warning("commit observation failed")
            return
        if (
            p.kind is PageKind.POPUP
            and before is PopupPhase.BLANK
            and p.state.popup_phase is PopupPhase.SIGNIN_COMMITTED
        ):
            self._view.show_popup(page, url.host)
        if p.kind is PageKind.SERVICE and p.state.committed_host is not None:
            self._deny_asks_for(page, origin_host=p.state.committed_host)
        p.owner.on_commit(page, obs, url)
        if obs is not None and p.kind in (PageKind.SERVICE, PageKind.POPUP) and self._hooks is not None:
            self._hooks.observation(obs)

    # ------------------------------------------------------------ FN-POLC-08 / 10 loads
    def app_load(self, page: PageId, url: str) -> None:
        """The engine loads exactly the URL the token is set for (one serialiser, ``url.serialise``)."""
        p = self._pages.get(page)
        if p is None:
            raise ValueError("unknown_page")
        u = parse_url(url)
        raw = serialise(u)
        p.state = nav.mark_app_start(p.state, u, now=self._clock.monotonic())
        self._engine.load(page, raw)

    def handoff_load(self, page: PageId, url: NormalizedUrl) -> None:
        p = self._pages.get(page)
        if p is None:
            raise ValueError("unknown_page")
        raw = serialise(url)
        p.state = nav.mark_handoff(p.state, url, now=self._clock.monotonic())
        self._engine.load(page, raw)

    # ------------------------------------------------------------ FN-POLC-09 close
    def close_page(self, page: PageId) -> None:
        p = self._pages.get(page)
        if p is None:
            return
        for child in list(p.popups):
            self.close_page(child)
        try:
            self._deny_asks_for(page)
        except Exception:
            log.exception("denying questions of a closed page failed")
        self._pages.pop(page, None)
        self._pending_popups.pop(page, None)
        if p.opener is not None and p.opener in self._pages:
            self._pages[p.opener].popups.discard(page)
        try:
            self._engine.close_page(page)
        except Exception:
            log.warning("engine close failed")
        if p.kind is PageKind.POPUP:
            self._write_audit((intent(AuditType.POPUP_CLOSED, p.state.opener, None),))
        try:
            p.owner.on_closed(page)
        except Exception:
            log.exception("page owner close handler failed")

    def set_lifecycle(self, page: PageId, discarded: bool) -> None:
        if page in self._pages:
            self._engine.set_lifecycle(page, discarded)

    def freeze(self, keep: PageId | None = None) -> None:
        """Sign-out step ② (D-068 B1): close every page except ``keep``, deny all questions, cancel downloads."""
        self._frozen = True
        self._admitted.clear()  # a download admitted before sign-out never reaches a dialog

        def step(fn: Callable[[], None], what: str) -> None:
            try:  # best effort: one failing step must not stop the rest of sign-out
                fn()
            except Exception:
                log.exception("freeze step failed: %s", what)

        step(self._dialogs.dismiss_all, "dismiss dialogs")
        for page in list(self._pages):
            if page != keep and page in self._pages and self._pages[page].opener is None:
                step(lambda page=page: self.close_page(page), "close page")  # type: ignore[misc]
        for rid in list(self._asks):
            step(lambda rid=rid: self._answer(rid, False, False), "deny question")  # type: ignore[misc]
        if self._downloads is not None:
            step(self._downloads.cancel_all, "cancel downloads")

    @property
    def frozen(self) -> bool:
        return self._frozen

    # ------------------------------------------------------------ FN-POLC-11 routing (P-02)
    def load_finished(self, page: PageId, result: LoadResult) -> None:
        self._route(page, lambda o: o.on_load_finished(page, result))

    def renderer_started(self, page: PageId, pid: int, start_time: int) -> None:
        self._route(page, lambda o: o.on_renderer_started(page, pid, start_time))

    def page_closed(self, page: PageId) -> None:
        self.close_page(page)

    def download_staged(self, request_id: int, staged_path: str, suggested_name: str) -> None:
        page = self._admitted.pop(request_id, None)
        if page is None or page not in self._pages or self._frozen:
            # Never admitted, its page is gone, or sign-out began: refuse and delete the staged file.
            log.warning("staged download refused")
            try:
                self._engine.cancel_download(request_id)
            except Exception:
                log.warning("cancel failed")
            if self._downloads is not None:
                self._downloads.refuse(request_id, staged_path)
            return
        if self._downloads is not None:
            self._downloads.on_staged(request_id, staged_path, suggested_name)
        self._close_download_helper(page)

    def download_failed(self, request_id: int) -> None:
        page = self._admitted.pop(request_id, None)
        if page is not None:
            self._close_download_helper(page)

    # ------------------------------------------------------------ right-click Download (ADR-0018)
    def download(self, page: PageId, url: str) -> None:
        """Any other link: what it points to, as "Save link" did."""
        if page not in self._pages or self._frozen:
            return
        try:
            self._engine.download(page, url)
        except Exception:
            log.warning("download did not start")

    def close_unless_downloading(self, page: PageId) -> bool:
        """A download helper page with no file on the way is closed (True)."""
        p = self._pages.get(page)
        if p is None or not _download_helper(p) or page in self._admitted.values():
            return False
        self.close_page(page)
        return True

    def _close_download_helper(self, page: PageId) -> None:
        p = self._pages.get(page)
        if p is not None and _download_helper(p):
            self.close_page(page)

    def notification_clicked(self, service: ServiceId) -> None:
        if self._hooks is not None and isinstance(service, ServiceId):
            self._hooks.open_in_service(service, None, None)

    def security_key_prompt(self, shown: bool) -> None:
        self._write_audit((AuditIntent(AuditType.SECURITY_KEY_PROMPT),))
