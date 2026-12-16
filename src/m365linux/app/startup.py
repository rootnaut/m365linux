"""MOD-START — start-up coordinator (FN-START-01…06).

One-way gate PENDING → PASSED / FAILED (BS-8). No SERVICE page exists before PASSED: MOD-WSC only
creates pages after ``on_startup_completed`` (D-067).
"""

from __future__ import annotations

import logging

from m365linux.app.common import profile_from_raw, write_audit
from m365linux.app.policy import PolicyCoordinator
from m365linux.app.ports import (
    AuditPort,
    BasePageOwner,
    ClockPort,
    DialogPort,
    PlatformPort,
    StorePort,
    ViewPort,
)
from m365linux.app.services import CrashService, UpdateService
from m365linux.app.types import GateState, PageId, PlatformCaps, StartupInput, TimerId
from m365linux.app.workspace import WorkspaceCoordinator
from m365linux.domain import catalogue as cat
from m365linux.domain import workspace as ws_domain
from m365linux.domain.audev import intent
from m365linux.domain.msg import message, snap_access_message
from m365linux.domain.types import AuditType, MessageKey, PageKind

log = logging.getLogger(__name__)

GATE_TIMEOUT_S = 10.0
EXIT_STARTUP_FAILED = 1
EXIT_SANDBOX = 2


class StartupCoordinator(BasePageOwner):
    def __init__(
        self,
        policy: PolicyCoordinator,
        workspace: WorkspaceCoordinator,
        view: ViewPort,
        dialogs: DialogPort,
        store: StorePort,
        audit: AuditPort,
        clock: ClockPort,
        platform: PlatformPort,
        updates: UpdateService,
        crash: CrashService,
    ):
        self._p = policy
        self._ws = workspace
        self._view = view
        self._dialogs = dialogs
        self._store = store
        self._audit = audit
        self._clock = clock
        self._platform = platform
        self._updates = updates
        self._crash = crash
        self._state = GateState.PENDING
        self._check_page: PageId | None = None
        self._timer: TimerId | None = None
        self._input = StartupInput(mode="normal")
        self._caps = PlatformCaps("other", screenshare=False)

    # ------------------------------------------------------------ FN-START-01
    def begin(self, inp: StartupInput) -> GateState:
        self._input = inp
        try:
            return self._begin(inp)
        except Exception:
            log.exception("start-up failed")
            self._fail(MessageKey.STARTUP_FAILED, EXIT_STARTUP_FAILED)
            return self._state

    def _begin(self, inp: StartupInput) -> GateState:
        if inp.wipe_failed:  # FR-F4-12: never continue with the old profile
            self._fail(MessageKey.WIPE_FAILED, EXIT_STARTUP_FAILED)
            return self._state
        if cat.validate_catalogue(cat.get_catalogue()):
            self._fail(MessageKey.STARTUP_FAILED, EXIT_STARTUP_FAILED, "service catalogue")
            return self._state
        settings, replaced = ws_domain.validate_settings(self._store.load_settings())
        profile, dropped = profile_from_raw(self._store.load_profile_state())
        if replaced or dropped:
            write_audit(self._audit, self._clock, (intent(AuditType.SETTINGS_CHANGED, None, None),))
        if inp.removed_env:
            log.info("removed environment variables: %s", ", ".join(inp.removed_env))  # names only
            write_audit(self._audit, self._clock, (intent(AuditType.ENV_REMOVED, None, None),))
        self._ws.load_state(settings, profile)
        self._caps = self._platform.capabilities()
        self._p.set_caps(self._caps)
        # FN-START-01 step 15: blank internal page first; no service loads before the gate passes.
        self._check_page = self._p.create_page(PageKind.BLANK_CHECK, self)
        self._timer = self._clock.schedule(GATE_TIMEOUT_S, self.on_gate_timeout)
        self._p.app_load(self._check_page, "about:blank")
        return self._state

    # ------------------------------------------------------------ FN-START-02 / 03
    def on_renderer_started(self, page: PageId, pid: int, start_time: int) -> None:
        if self._state is not GateState.PENDING or page != self._check_page:
            return  # late, duplicate or foreign events are ignored (one-way state machine)
        self._cancel_timer()
        try:
            status = self._platform.verify_sandbox(pid, start_time)
        except Exception:
            status = None
        if status is None or not status.ok:
            self._fail(MessageKey.SANDBOX_MISSING, EXIT_SANDBOX)
            return
        self._state = GateState.PASSED
        write_audit(self._audit, self._clock, (intent(AuditType.STARTUP_CHECK, None, None),))
        page_to_close = self._check_page
        self._check_page = None
        if page_to_close is not None:
            self._p.close_page(page_to_close)
        self.after_gate()

    def on_gate_timeout(self) -> None:
        self._timer = None
        if self._state is GateState.PENDING:
            self._fail(MessageKey.SANDBOX_MISSING, EXIT_SANDBOX)

    def on_closed(self, page: PageId) -> None:
        if page == self._check_page and self._state is GateState.PENDING:
            self._check_page = None
            self._fail(MessageKey.SANDBOX_MISSING, EXIT_SANDBOX)

    # ------------------------------------------------------------ FN-START-04
    def after_gate(self) -> None:
        inp = self._input
        if self._caps.snap_off:  # at start: Chromium never asks for a camera it cannot see (ADR-0019)
            self._view.show_message(snap_access_message(self._caps.snap_off))
        if inp.signout_server_failed:
            self._view.show_message(message(MessageKey.SIGNOUT_SERVER_FAILED))
        self._ws.on_startup_completed(previous_session=inp.previous_session_exists)
        settings = self._ws.settings
        if settings.start_minimised and inp.previous_session_exists:
            self._view.start_hidden()  # first run always shows the welcome screen (UC-01)
        if settings.update_opt_in is None:
            asked = [False]

            def answer(ok: bool) -> None:
                if asked[0]:
                    return  # answered at most once (DialogPort contract)
                asked[0] = True
                raw = ws_domain.settings_to_raw(self._ws.settings)
                raw["update_opt_in"] = ok
                self._ws.apply_settings(raw)

            self._dialogs.ask_update_opt_in(answer)
        elif settings.update_opt_in:
            self._updates.set_opt_in(True)
        if self._crash.has_unoffered():
            self._crash.offer_report()

    # ------------------------------------------------------------ FN-START-06
    def gate_state(self) -> GateState:
        return self._state

    # ------------------------------------------------------------ internals
    def _fail(self, key: MessageKey, code: int, check: str = "start-up") -> None:
        """The single quit path (BS-8)."""
        if self._state is GateState.FAILED:
            return
        self._state = GateState.FAILED
        try:
            self._cancel_timer()
            write_audit(self._audit, self._clock, (intent(AuditType.STARTUP_CHECK, None, None),))
            params = {"check": check} if key is MessageKey.STARTUP_FAILED else {}
            self._view.show_message(message(key, **params))
        except Exception:
            log.exception("start-up failure report failed")
        finally:
            self._view.quit(code)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._clock.cancel(self._timer)
            self._timer = None
