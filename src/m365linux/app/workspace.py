"""MOD-WSC — workspace coordinator (FN-WSC-01…15).

Implements ``UserCommandPort`` (P-16), ``WorkspaceHooks`` and the ``PageOwner`` of SERVICE pages.
Owns the ``Workspace`` and ``SignInState``. Calls only downwards (MOD-POLC, services); MOD-START tells it
when the start-up gate passed (D-067: no mutual calls).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import replace

from m365linux.app.common import write_audit
from m365linux.app.policy import PolicyCoordinator
from m365linux.app.ports import (
    AuditPort,
    BasePageOwner,
    ClockPort,
    NotifyPort,
    PlatformPort,
    StorePort,
    ViewPort,
)
from m365linux.app.services import CrashService, OrgService, SessionService, UpdateService
from m365linux.app.types import PageId, ProfileState, SidebarItem, SidebarModel, TimerId
from m365linux.domain import catalogue as cat
from m365linux.domain import dlp, perm, signin
from m365linux.domain import workspace as ws_domain
from m365linux.domain.audev import intent
from m365linux.domain.msg import message, snap_access_message
from m365linux.domain.types import (
    AuditType,
    CommitObservation,
    LinkDownload,
    LoadResult,
    MailFields,
    MessageKey,
    NormalizedUrl,
    OrgHosts,
    PageKind,
    PermissionType,
    RememberedPermissions,
    ServiceId,
    Settings,
    SignInState,
    UtilityPurpose,
    Workspace,
    WsAction,
    WsActionKind,
)
from m365linux.domain.url import build_compose_url, parse_origin, parse_url, serialise

log = logging.getLogger(__name__)

TICK_S = 30.0


class WorkspaceCoordinator(BasePageOwner):
    def __init__(
        self,
        policy: PolicyCoordinator,
        view: ViewPort,
        store: StorePort,
        audit: AuditPort,
        clock: ClockPort,
        notify: NotifyPort,
        platform: PlatformPort,
        session: SessionService,
        updates: UpdateService,
        crash: CrashService,
    ):
        self._p = policy
        self._view = view
        self._store = store
        self._audit = audit
        self._clock = clock
        self._notify = notify
        self._platform = platform
        self._session = session
        self._updates = updates
        self._crash = crash
        self._org_service: OrgService | None = None
        self._settings = Settings()
        self._profile = ProfileState()
        self._ws: Workspace = ws_domain.initial_workspace(Settings().visible, Settings().suspend_delay_s, False)
        self._signin = signin.initial_signin_state()
        self._pages: dict[ServiceId, PageId] = {}
        self._gate_passed = False
        self._pending_link: str | None = None
        self._lookup_page: PageId | None = None
        self._tick_timer: TimerId | None = None
        self._snap_off: tuple[str, ...] = ()  # the snap's camera/microphone plugs that are off (ADR-0019)

    # ------------------------------------------------------------ wiring
    def set_org_service(self, org: OrgService) -> None:
        self._org_service = org

    def load_state(self, settings: Settings, profile: ProfileState) -> None:
        """Called by MOD-START with validated settings and profile state (before the gate)."""
        self._settings = settings
        self._profile = profile
        self._ws = ws_domain.initial_workspace(settings.visible, settings.suspend_delay_s, profile.org is not None)
        self._p.set_context(profile.org, settings.office_in_app, settings.notifications)
        self._p.set_remembered(profile.remembered, self._remembered_changed)
        self._notify.set_enabled(settings.notifications)

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def workspace(self) -> Workspace:
        return self._ws

    @property
    def signin_state(self) -> SignInState:
        return self._signin

    def on_startup_completed(self, previous_session: bool, snap_off: tuple[str, ...] = ()) -> None:
        """MOD-START's "gate passed" event. Welcome screen first (UC-01) unless a session exists."""
        self._gate_passed = True
        self._snap_off = snap_off
        self._schedule_tick()
        if previous_session:
            self.select_service(ServiceId.OUTLOOK)  # signed in with Teams' session: mail alerts from the start
            self.select_service(ServiceId.TEAMS)
        else:
            self._view.show_welcome()
        self._update_sidebar()
        if self._pending_link is not None:
            link, self._pending_link = self._pending_link, None
            self.open_link(link)

    def open_link(self, raw: str) -> None:
        """A Teams meeting/chat link from another app (D-101): opens in the Teams tab, after start-up.
        An empty one means the app was simply started again (launcher, dock): show the window."""
        if not raw:
            self.show_window()
            return
        if not self._gate_passed:
            self._pending_link = raw
            return
        url = cat.meeting_link(raw)
        if url is None or self._p.frozen:
            self._view.show_message(message(MessageKey.BLOCKED_LINK))
            return
        self.open_in_service(ServiceId.TEAMS, url, None)
        self._view.bring_to_front()

    # ------------------------------------------------------------ UserCommandPort (P-16)
    def sign_in(self) -> None:
        self.select_service(ServiceId.TEAMS)

    def select_service(self, s: ServiceId) -> None:
        if not self._gate_passed or self._p.frozen:
            return
        try:
            self._ws, actions = ws_domain.select_service(self._ws, s, self._clock.monotonic())
        except Exception:
            log.warning("unknown service selected")
            return
        self._execute(actions)

    def retry(self, s: ServiceId) -> None:
        if not self._gate_passed or self._p.frozen:
            return
        self._ws, _ = ws_domain.observe_load(self._ws, s, LoadResult.OK)
        page = self._pages.get(s)
        url = cat.start_url(s, self._profile.org, self._profile.personal)
        if page is not None and url is not None:
            self._p.app_load(page, url)
            self._view.show_service(s, page)
        else:
            self.select_service(s)
        self._update_sidebar()

    def retry_org(self) -> None:
        self.start_org_lookup()

    def sign_out(self) -> None:
        """D-068 B1: ① marker ② freeze ③ Microsoft sign-out ④ restart."""
        if not self._freeze_for_signout():
            return
        page: PageId | None = None
        try:
            page = self._p.create_page(PageKind.UTILITY, self._session, purpose=UtilityPurpose.SIGN_OUT)
        except Exception:
            log.exception("sign-out page could not be created")
        self._session.begin_server_signout(page, self._p.app_load)

    def wipe_offline(self) -> None:
        if self._freeze_for_signout():
            self._session.begin_server_signout(None, self._p.app_load)

    def _freeze_for_signout(self) -> bool:
        """Steps ① and ②. Once the marker is on disk, every later step runs whatever fails."""
        ok = self._session.write_intent_marker()
        try:
            self._p.freeze()
            self._cancel_tick()
        except Exception:
            log.exception("freeze failed")
        if not ok:
            self._view.show_message(message(MessageKey.WIPE_NOT_DONE))
        return ok

    def apply_settings(self, raw: Mapping[str, object]) -> None:
        new, _replaced = ws_domain.validate_settings(raw)
        old = self._settings
        self._ws, actions = ws_domain.apply_settings(
            self._ws, new.visible, new.suspend_delay_s, now=self._clock.monotonic()
        )
        self._settings = new
        self._execute(actions)
        try:
            self._store.save_settings(new)
        except Exception:
            log.error("settings save failed")
            self._view.show_message(message(MessageKey.SAVE_FAILED, what="the settings"))
        self._p.set_context(self._profile.org, new.office_in_app, new.notifications)
        if new.office_in_app and not old.office_in_app and self._profile.org is None and not self._profile.personal:
            self.start_org_lookup()  # only own-organisation files open in the app: learn its address (asks once)
        if new.notifications != old.notifications:
            self._notify.set_enabled(new.notifications)
        if new.autostart != old.autostart:
            try:
                ok = self._platform.set_autostart(new.autostart)
            except Exception:
                ok = False
            if not ok:
                self._view.show_message(message(MessageKey.SAVE_FAILED, what="start with your desktop"))
        if new.update_opt_in != old.update_opt_in:
            self._updates.set_opt_in(bool(new.update_opt_in))
        write_audit(self._audit, self._clock, (intent(AuditType.SETTINGS_CHANGED, None, None),))

    def revoke_permission(self, origin: str, ptype: PermissionType) -> None:
        try:
            o = parse_origin(origin)
        except Exception:
            log.error("revoke: invalid origin")
            self._view.show_message(message(MessageKey.SAVE_FAILED, what="the permission"))
            return
        remembered, intents = perm.revoke(o, ptype, self._p.remembered)
        self._p.set_remembered(remembered)
        self._remembered_changed(remembered)  # shows SAVE_FAILED itself: the grant would return at restart
        write_audit(self._audit, self._clock, intents, self._profile.org)

    def check_updates(self, done: Callable[[str | None, bool], None]) -> None:
        self._updates.check_manually(done)

    def report_crash(self) -> None:
        self._crash.offer_report()

    def show_window(self) -> None:
        self._view.bring_to_front()

    def quit(self) -> None:
        self._view.quit(0)

    # ------------------------------------------------------------ WorkspaceHooks
    def open_in_service(self, s: ServiceId, url: NormalizedUrl | None, compose: MailFields | None) -> None:
        """FN-WSC-11: hand-off; an unloaded service opens the target directly (no start page first)."""
        if not self._gate_passed or self._p.frozen:
            return
        target: NormalizedUrl | None = url
        if compose is not None:
            try:
                target = parse_url(build_compose_url(cat.compose_template(), compose))
            except Exception:
                return
        try:
            self._ws, actions = ws_domain.select_service(self._ws, s, self._clock.monotonic())
        except Exception:
            return
        if target is None or self._ws.active is not s:
            # Notification click, or the service is hidden/disabled: the workspace decides (D-067),
            # no page is ever created behind its back.
            self._execute(actions)
            return
        loaded_now = any(a.kind is WsActionKind.LOAD for a in actions)
        page = self._pages.get(s)
        if loaded_now or page is None:
            page = self._p.create_page(PageKind.SERVICE, self, s)
            self._pages[s] = page
        elif any(a.kind is WsActionKind.RESUME for a in actions):
            self._p.set_lifecycle(page, False)
        self._p.handoff_load(page, target)
        self._view.show_service(s, page)
        self._update_sidebar()

    def observation(self, obs: CommitObservation) -> None:
        if obs.url.host in cat.PERSONAL_HOSTS and not self._profile.personal:
            self._profile = replace(self._profile, personal=True)  # later tabs open at personal addresses
            self._save_profile()
        new, intents = signin.observe_commit(self._signin, obs)
        if new is self._signin:
            return
        self._signin = new
        write_audit(self._audit, self._clock, intents, self._profile.org)
        self._update_sidebar()
        if new is SignInState.SIGNED_IN and self._snap_off and not self._profile.snap_notice_shown:
            # Once, after sign-in: the snap sees no camera or microphone, so Teams never asks for one (ADR-0019).
            self._view.show_message(snap_access_message(self._snap_off))
            self._profile = replace(self._profile, snap_notice_shown=True)
            self._save_profile()

    def is_shown(self, page: PageId) -> bool:
        return self._ws.active is not None and self._pages.get(self._ws.active) == page

    def page_for_service(self, s: ServiceId) -> PageId | None:
        return self._pages.get(s)

    # ------------------------------------------------------------ PageOwner (SERVICE pages)
    def on_load_finished(self, page: PageId, result: LoadResult) -> None:
        s = self._service_of(page)
        if s is None:
            return
        self._ws, actions = ws_domain.observe_load(self._ws, s, result)
        self._execute(actions)
        self._update_sidebar()

    def on_closed(self, page: PageId) -> None:
        s = self._service_of(page)
        if s is not None:
            self._pages.pop(s, None)

    # ------------------------------------------------------------ right-click Download (ADR-0018)
    def download_link(self, page: PageId, url: str) -> None:
        if not self._gate_passed or self._p.frozen:
            return
        try:
            u = parse_url(url)
        except Exception:
            return
        org = self._profile.org
        kind, target = dlp.link_download(u, org)
        if kind is LinkDownload.FILE:
            try:
                helper = self._p.create_page(PageKind.UTILITY, BasePageOwner(), purpose=UtilityPurpose.DOWNLOAD)
            except Exception:
                return
            self._p.app_load(helper, serialise(target))
            self._clock.schedule(dlp.HELPER_DOWNLOAD_TIMEOUT_S, lambda: self._download_gave_up(helper))
        elif kind is LinkDownload.FOLDER:
            service = cat.service_for_url(target, org)
            if service is not None:
                self.open_in_service(service, target, None)
        elif kind is LinkDownload.NEEDS_ORG:
            self._view.show_message(message(MessageKey.DOWNLOAD_NEEDS_ORG))
        else:
            self._p.download(page, url)

    def _download_gave_up(self, helper: PageId) -> None:
        if self._p.close_unless_downloading(helper):
            self._view.show_message(message(MessageKey.LINK_NOT_DOWNLOADED))

    # ------------------------------------------------------------ organisation lookup
    def start_org_lookup(self) -> None:
        org = self._org_service
        if org is None or org.active or not self._gate_passed or self._p.frozen:
            return
        try:
            page = self._p.create_page(PageKind.UTILITY, org, purpose=UtilityPurpose.ORG_LOOKUP)
        except Exception:
            return
        self._lookup_page = page
        org.start(page)
        self._p.app_load(page, cat.ORG_LOOKUP_URL)

    def on_org_result(self, hosts: OrgHosts | None, page: PageId) -> None:
        """Callback from MOD-ORG (FN-WSC-08); the lookup page is closed on every path."""
        self._lookup_page = None
        self._p.close_page(page)
        if hosts is not None:
            self._profile = replace(self._profile, org=hosts)
            if not self._save_profile():
                self._view.show_message(message(MessageKey.SAVE_FAILED, what="your organisation"))
        self._ws, actions = ws_domain.set_org_confirmed(self._ws, hosts is not None)
        self._p.set_context(self._profile.org, self._settings.office_in_app, self._settings.notifications)
        self._execute(actions)
        if hosts is None:
            self._view.show_message(message(MessageKey.ORG_NOT_FOUND), action=self.retry_org)
        self._update_sidebar()

    # ------------------------------------------------------------ internals
    def _execute(self, actions: tuple[WsAction, ...]) -> None:
        for a in actions:
            try:
                self._execute_one(a)
            except Exception:
                log.exception("workspace action failed")
        self._update_sidebar()

    def _execute_one(self, a: WsAction) -> None:
        s = a.service
        page = self._pages.get(s)
        if a.kind is WsActionKind.LOAD or (a.kind is WsActionKind.SHOW and page is None):
            url = cat.start_url(s, self._profile.org, self._profile.personal)
            if url is None:
                return
            if page is None:
                page = self._p.create_page(PageKind.SERVICE, self, s)
                self._pages[s] = page
            self._p.app_load(page, url)
            if a.kind is WsActionKind.SHOW:
                self._view.show_service(s, page)
        elif a.kind is WsActionKind.RESUME and page is not None:
            self._p.set_lifecycle(page, False)
        elif a.kind is WsActionKind.SHOW and page is not None:
            self._view.show_service(s, page)
        elif a.kind is WsActionKind.SUSPEND and page is not None:
            self._p.set_lifecycle(page, True)
        elif a.kind is WsActionKind.CLOSE_POPUPS and page is not None:
            for popup in self._p.popups_of(page):
                self._p.close_page(popup)
        elif a.kind is WsActionKind.UNLOAD and page is not None:
            self._pages.pop(s, None)
            self._p.close_page(page)
        elif a.kind is WsActionKind.SHOW_OFFLINE:
            self._view.show_offline(s)
        elif a.kind is WsActionKind.OFFER_ORG:
            self.start_org_lookup()

    def _service_of(self, page: PageId) -> ServiceId | None:
        return next((s for s, p in self._pages.items() if p == page), None)

    def _schedule_tick(self) -> None:
        self._cancel_tick()
        self._tick_timer = self._clock.schedule(TICK_S, self._tick)

    def _cancel_tick(self) -> None:
        if self._tick_timer is not None:
            self._clock.cancel(self._tick_timer)
            self._tick_timer = None

    def _tick(self) -> None:
        self._tick_timer = None
        if self._p.frozen:
            return
        self._ws, actions = ws_domain.tick(self._ws, self._clock.monotonic())
        self._execute(actions)
        self._schedule_tick()

    def _remembered_changed(self, r: RememberedPermissions) -> None:
        self._profile = replace(self._profile, remembered=r)
        if not self._save_profile():
            self._view.show_message(message(MessageKey.SAVE_FAILED, what="the permission"))

    def _save_profile(self) -> bool:
        try:
            self._store.save_profile_state(self._profile)
            return True
        except Exception:
            log.error("profile state save failed")
            return False

    def _update_sidebar(self) -> None:
        items = tuple(
            SidebarItem(s, cat.get_service(s).name, slot.enabled, s is self._ws.active, slot.offline)
            for s, slot in self._ws.slots.items()
            if slot.visible
        )
        self._view.update_sidebar(SidebarModel(items, self._signin is SignInState.SIGNED_IN))
