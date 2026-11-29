"""Regression tests for the 2026-11-28 review of 96c078d..HEAD (D-081).

One test (or small group) per finding; each would fail on the code before the fix.
"""

from __future__ import annotations

import pytest

from m365linux.domain import catalogue as cat
from m365linux.domain import nav
from m365linux.domain import workspace as ws_domain
from m365linux.domain.msg import message
from m365linux.domain.types import (
    AuditType,
    FrameKind,
    LoadResult,
    MessageKey,
    NavContext,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    PageKind,
    PermDecisionKind,
    PermissionType,
    ServiceId,
    Settings,
    UtilityPurpose,
)
from m365linux.domain.url import parse_url, serialise

from .test_coordinators import PATHS, TEAMS, World

CTX = NavContext(None, True, 0.0)


def ev(url, typ=NavType.LINK, user=False, frame=FrameKind.MAIN):
    return NavigationEvent(url, frame, typ, user)


def signed_in(settings=None, profile=None):
    w = World(settings=settings, profile=profile)
    w.boot()
    w.ws.sign_in()
    teams = w.page(ServiceId.TEAMS)
    assert w.nav(teams, TEAMS, typ=NavType.TYPED) is NavDecisionKind.ALLOW
    w.commit(teams, TEAMS)
    w.clock.run_due()
    return w, teams


# ---------------------------------------------------------------- nav: every failed main-frame decision ends the chain
class TestChainEndsOnFailure:
    def clicked(self):
        st = nav.new_page_state(PageKind.SERVICE, ServiceId.TEAMS)
        r = nav.decide_navigation(ev("https://teams.microsoft.com/l/x", user=True), st, CTX)
        assert r.decision.kind is NavDecisionKind.ALLOW and r.state.chain_own_hop
        return r.state

    def test_unparsable_redirect_ends_chain(self):
        r = nav.decide_navigation(ev("https://teams.microsoft.com/a/../b", NavType.REDIRECT), self.clicked(), CTX)
        assert r.decision.kind is NavDecisionKind.BLOCK
        assert not r.state.chain_own_hop and not r.state.chain_click and r.state.last_main_nav_type is None

    def test_long_clicked_external_link_blocks_and_ends_chain(self):
        long_url = "https://example.com/?q=" + "a" * 3000  # parses (8 KB) but too long to hand off (2 KB)
        r = nav.decide_navigation(ev(long_url, user=True), self.clicked(), CTX)
        assert r.decision.kind is NavDecisionKind.BLOCK
        assert not r.state.chain_own_hop and r.state.last_main_nav_type is None

    def test_unparsable_subframe_leaves_main_chain_alone(self):
        st = self.clicked()
        r = nav.decide_navigation(ev("https://x/a/../b", frame=FrameKind.SUB), st, CTX)
        assert r.decision.kind is NavDecisionKind.BLOCK and r.state == st


class TestSerialise:
    @pytest.mark.parametrize(
        "raw",
        [
            "https://teams.microsoft.com/v2/",
            "about:blank",
            "https://x.sharepoint.com/:w:/r/a?b=1#c",
            cat.sign_out_url(),
        ],
    )
    def test_round_trip(self, raw):
        u = parse_url(raw)
        assert parse_url(serialise(u)) == u


# ---------------------------------------------------------------- downloads
class TestDownloadsAfterFreeze:
    def test_admitted_before_signout_never_reaches_a_dialog(self):
        w, teams = signed_in()
        assert w.policy.admit_download(teams, 9)
        w.ws.sign_out()
        staged = f"{PATHS.staging}/9/x.pdf"
        w.policy.download_staged(9, staged, "x.pdf")
        assert w.dialogs.downloads == [] and staged in w.files.deleted
        assert "DOWNLOAD_REFUSED" in w.audit.types()

    def test_page_closed_between_admit_and_stage(self):
        w, teams = signed_in()
        assert w.policy.admit_download(teams, 9)
        w.policy.close_page(teams)
        staged = f"{PATHS.staging}/9/x.pdf"
        w.policy.download_staged(9, staged, "x.pdf")
        assert w.dialogs.downloads == [] and staged in w.files.deleted

    def test_dialog_failure_moves_on_to_next_download(self):
        w, teams = signed_in()

        def broken(*a):
            raise RuntimeError("dialog")

        w.dialogs.confirm_download = broken  # type: ignore[method-assign]
        assert w.policy.admit_download(teams, 1)
        w.policy.download_staged(1, f"{PATHS.staging}/1/a.pdf", "a.pdf")
        assert w.downloads._current is None and f"{PATHS.staging}/1/a.pdf" in w.files.deleted

    def test_symlink_check_raising_refuses(self):
        w, teams = signed_in()

        def boom(p):
            raise OSError("io")

        w.files.is_symlink = boom  # type: ignore[method-assign]
        assert w.policy.admit_download(teams, 2)
        w.policy.download_staged(2, f"{PATHS.staging}/2/a.pdf", "a.pdf")
        assert w.dialogs.downloads == [] and "DOWNLOAD_REFUSED" in w.audit.types()


# ---------------------------------------------------------------- sign-out (D-068 B1)
class TestSignOut:
    def test_order_marker_close_signout_restart(self):
        w, _teams = signed_in()
        log: list[str] = []
        files_marker, eng_close, eng_load = w.files.write_marker, w.engine.close_page, w.engine.load
        w.files.write_marker = lambda p: log.append("marker") or files_marker(p)  # type: ignore[method-assign]
        w.engine.close_page = lambda p: log.append("close") or eng_close(p)  # type: ignore[method-assign]
        w.engine.load = lambda p, u: log.append("load:" + u) or eng_load(p, u)  # type: ignore[method-assign]
        w.ws.sign_out()
        signout_page = w.engine.loads[-1][0]
        w.policy.load_finished(signout_page, LoadResult.OK)
        assert log[0] == "marker" and "close" in log
        assert log.index("load:" + cat.sign_out_url()) > max(i for i, x in enumerate(log) if x == "close")
        assert w.restart.count == 1

    def test_marker_failure_closes_but_never_signs_out(self):
        w, teams = signed_in()
        w.files.marker_ok = False
        w.ws.sign_out()
        assert teams in w.engine.closed and w.restart.count == 0
        assert w.view.messages[-1] == message(MessageKey.WIPE_NOT_DONE)
        assert not any(u == cat.sign_out_url() for _, u in w.engine.loads)

    def test_broken_owner_does_not_stop_freeze_or_signout(self):
        w, teams = signed_in()

        def broken(page):
            raise RuntimeError("owner")

        w.ws.select_service(ServiceId.OUTLOOK)
        w.ws.on_closed = broken  # type: ignore[method-assign]
        w.ws.sign_out()
        assert teams in w.engine.closed and w.page(ServiceId.OUTLOOK) in w.engine.closed
        assert w.engine.loads[-1][1] == cat.sign_out_url()

    def test_failed_status_marker_is_reported_now(self):
        w, _ = signed_in()
        w.ws.sign_out()
        w.files.marker_ok = False  # the .signout-failed marker can't be written
        w.policy.load_finished(w.engine.loads[-1][0], LoadResult.NETWORK_ERROR)
        assert message(MessageKey.SIGNOUT_SERVER_FAILED) in w.view.messages and w.restart.count == 1

    def test_restart_failure_tells_user(self):
        w, _ = signed_in()

        def boom():
            raise OSError("exec")

        w.restart.restart = boom  # type: ignore[method-assign]
        w.ws.sign_out()
        w.policy.load_finished(w.engine.loads[-1][0], LoadResult.OK)
        assert w.view.messages[-1] == message(MessageKey.SIGNOUT_RESTART_FAILED)


# ---------------------------------------------------------------- persistence failures are visible
class TestSaveFailures:
    def test_revoke_not_saved_is_shown(self):
        w, _ = signed_in()

        def boom(p):
            raise OSError("disk")

        w.store.save_profile_state = boom  # type: ignore[method-assign]
        w.ws.revoke_permission("https://teams.microsoft.com", PermissionType.MIC)
        assert w.view.messages[-1] == message(MessageKey.SAVE_FAILED, what="the permission")

    def test_revoke_bad_origin_is_shown(self):
        w, _ = signed_in()
        w.ws.revoke_permission("not an origin", PermissionType.MIC)
        assert w.view.messages[-1] == message(MessageKey.SAVE_FAILED, what="the permission")

    def test_settings_save_failure_message(self):
        w, _ = signed_in()

        def boom(s):
            raise OSError("disk")

        w.store.save_settings = boom  # type: ignore[method-assign]
        w.ws.apply_settings(ws_domain.settings_to_raw(Settings(suspend_delay_s=300)))
        assert w.view.messages[-1] == message(MessageKey.SAVE_FAILED, what="the settings")


# ---------------------------------------------------------------- start-up
class TestStartup:
    def test_fail_still_quits_when_message_fails(self):
        w = World()

        def boom(m, action=None):
            raise RuntimeError("view")

        w.view.show_message = boom  # type: ignore[method-assign]
        w.start.begin(
            __import__("m365linux.app.types", fromlist=["StartupInput"]).StartupInput("normal", wipe_failed=True)
        )
        assert ("quit", 1) in w.view.calls

    def test_start_minimised_with_previous_session(self):
        raw = ws_domain.settings_to_raw(Settings(start_minimised=True, update_opt_in=False))
        w = World(settings=raw)
        w.boot(previous_session_exists=True)
        assert ("start_hidden",) in w.view.calls

    def test_first_run_never_starts_hidden(self):
        raw = ws_domain.settings_to_raw(Settings(start_minimised=True, update_opt_in=False))
        w = World(settings=raw)
        w.boot()
        assert ("start_hidden",) not in w.view.calls


# ---------------------------------------------------------------- organisation lookup
def test_org_dialog_failure_finishes_lookup():
    w, _ = signed_in()

    def boom(hosts, cb):
        raise RuntimeError("dialog")

    w.dialogs.confirm_org = boom  # type: ignore[method-assign]
    w.ws.select_service(ServiceId.ONEDRIVE)
    lookup = next(p for p in range(101, 200) if w.policy.kind_of(p) is PageKind.UTILITY)
    w.org.on_org_candidate(lookup, parse_url("https://contoso-my.sharepoint.com/personal/u"))
    assert not w.org.active and lookup in w.engine.closed


# ---------------------------------------------------------------- workspace drift and settings
def test_handoff_to_hidden_service_creates_no_page():
    raw = ws_domain.settings_to_raw(Settings(visible=frozenset({ServiceId.TEAMS, ServiceId.OUTLOOK})))
    w, _ = signed_in(settings=raw)
    before = len(w.service_pages())
    w.ws.open_in_service(ServiceId.WORD, parse_url("https://contoso.sharepoint.com/a.docx"), None)
    assert len(w.service_pages()) == before and w.page(ServiceId.WORD) is None


def test_notifications_off_denies_permission():
    raw = ws_domain.settings_to_raw(Settings(notifications=False))
    w, teams = signed_in(settings=raw)
    d = w.policy.decide_permission(teams, 50, "https://teams.microsoft.com", PermissionType.NOTIFICATIONS)
    assert d is PermDecisionKind.DENY


def test_notifications_on_still_granted():
    w, teams = signed_in()
    d = w.policy.decide_permission(teams, 50, "https://teams.microsoft.com", PermissionType.NOTIFICATIONS)
    assert d is PermDecisionKind.GRANT


# ---------------------------------------------------------------- page specs
class TestPageSpecs:
    def test_illegal_specs_refused(self):
        w = World()
        owner = w.ws
        with pytest.raises(ValueError):
            w.policy.create_page(PageKind.SERVICE, owner)
        with pytest.raises(ValueError):
            w.policy.create_page(PageKind.UTILITY, owner)
        with pytest.raises(ValueError):
            w.policy.create_page(PageKind.UTILITY, owner, ServiceId.TEAMS, UtilityPurpose.SIGN_OUT)

    def test_only_signout_page_while_frozen(self):
        w, _ = signed_in()
        w.policy.freeze()
        with pytest.raises(RuntimeError):
            w.policy.create_page(PageKind.UTILITY, w.org, purpose=UtilityPurpose.ORG_LOOKUP)
        assert w.policy.create_page(PageKind.UTILITY, w.session, purpose=UtilityPurpose.SIGN_OUT)


def test_stale_popup_state_cleared_by_next_request():
    w, teams = signed_in()
    w.policy._pending_popups[teams] = object()  # type: ignore[assignment]
    w.policy.decide_new_window(teams, None)  # type: ignore[arg-type]  # raises inside → BLOCK
    assert w.policy.open_popup(teams) is None


def test_audit_clock_failure_never_breaks_caller():
    from m365linux.app.common import write_audit

    class BadClock:
        def now_utc(self):
            raise RuntimeError("clock")

    write_audit(None, BadClock(), ())  # type: ignore[arg-type]
    assert AuditType.SIGNOUT  # reached without raising


class TestDiscardOnlyInsideStaging:
    @pytest.mark.parametrize(
        "path",
        ["/home/u/.ssh/id_rsa", f"{PATHS.staging}/10/x.pdf", f"{PATHS.staging}/9/../../x", f"{PATHS.staging}/9/a/b"],
    )
    def test_refuse_never_deletes_outside_request_folder(self, path):
        w, _ = signed_in()
        w.policy.download_staged(9, path, "x.pdf")  # never admitted → refuse
        assert w.files.deleted == [] and "DOWNLOAD_REFUSED" in w.audit.types()

    def test_refuse_deletes_inside_request_folder(self):
        w, _ = signed_in()
        w.policy.download_staged(9, f"{PATHS.staging}/9/x.pdf", "x.pdf")
        assert w.files.deleted == [f"{PATHS.staging}/9/x.pdf"]
