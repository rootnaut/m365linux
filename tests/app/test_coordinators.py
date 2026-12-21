"""MOD-START + MOD-WSC wired with MOD-POLC and the services (fakes only): use-case walks."""

from __future__ import annotations

import pytest

from m365linux.app.policy import PolicyCoordinator
from m365linux.app.services import (
    CrashService,
    DownloadService,
    OrgService,
    SessionService,
    UpdateService,
)
from m365linux.app.startup import GATE_TIMEOUT_S, StartupCoordinator
from m365linux.app.types import GateState, PlatformCaps, StartupInput
from m365linux.app.workspace import TICK_S, WorkspaceCoordinator
from m365linux.domain import catalogue as cat
from m365linux.domain.paths import app_paths
from m365linux.domain.types import (
    CommitEvent,
    FrameKind,
    LoadResult,
    MailFields,
    MessageKey,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    OrgHosts,
    PageKind,
    PermissionType,
    ServiceId,
    SignInState,
    UtilityPurpose,
)
from m365linux.domain.url import parse_url

from .fakes import (
    FakeAudit,
    FakeBrowser,
    FakeClock,
    FakeDialogs,
    FakeEngine,
    FakeFiles,
    FakeNotify,
    FakePlatform,
    FakeRestart,
    FakeStore,
    FakeView,
)
from .test_services import FakeCrashStore, FakeNet

PATHS = app_paths({"HOME": "/home/u", "XDG_RUNTIME_DIR": "/run/user/1000"})
TEAMS = "https://teams.microsoft.com/v2/"


class World:
    def __init__(self, settings=None, profile=None, sandbox_ok=True, marker_ok=True):
        self.engine, self.view, self.dialogs = FakeEngine(), FakeView(), FakeDialogs()
        self.audit, self.browser, self.clock = FakeAudit(), FakeBrowser(), FakeClock()
        self.store = FakeStore(settings, profile)
        self.notify, self.platform = FakeNotify(), FakePlatform(sandbox_ok=sandbox_ok)
        self.files, self.restart = FakeFiles(marker_ok=marker_ok), FakeRestart()
        self.policy = PolicyCoordinator(self.engine, self.view, self.dialogs, self.audit, self.browser, self.clock)
        self.session = SessionService(self.files, self.audit, self.clock, self.restart, PATHS, self.view)
        self.updates = UpdateService(FakeNet(), self.view, self.browser, self.clock, "0.1.0", "", "")
        self.crash_store = FakeCrashStore()
        self.crash = CrashService(self.crash_store, self.dialogs, self.browser, self.audit, self.clock,
                                  ("/home/u",), None, "0.1.0", "https://example.org/p/issues/new")  # fmt: skip
        self.ws = WorkspaceCoordinator(self.policy, self.view, self.store, self.audit, self.clock, self.notify,
                                       self.platform, self.session, self.updates, self.crash)  # fmt: skip
        self.org = OrgService(self.dialogs, self.audit, self.clock, self.ws.on_org_result, load=self.policy.app_load)
        self.ws.set_org_service(self.org)
        self.downloads = DownloadService(self.dialogs, self.files, self.view, self.audit, self.clock,
                                         PATHS.staging, "/home/u/Downloads")  # fmt: skip
        self.policy.set_hooks(self.ws)
        self.policy.set_downloads(self.downloads)
        self.start = StartupCoordinator(self.policy, self.ws, self.view, self.dialogs, self.store, self.audit,
                                        self.clock, self.platform, self.updates, self.crash)  # fmt: skip

    def boot(self, **inp):
        state = self.start.begin(StartupInput(mode="normal", **inp))
        if state is GateState.PENDING:
            check = self.check_page()
            self.policy.renderer_started(check, 4242, 1)
        self.clock.run_due()
        return self.start.gate_state()

    def check_page(self):
        return next(p for p in range(101, 200) if self.policy.kind_of(p) is PageKind.BLANK_CHECK)

    def page(self, s):
        return self.ws.page_for_service(s)

    def commit(self, page, url):
        self.policy.page_committed(page, CommitEvent(url, FrameKind.MAIN))

    def nav(self, page, url, typ=NavType.LINK, user=False):
        return self.policy.decide_navigation(page, NavigationEvent(url, FrameKind.MAIN, typ, user))

    def service_pages(self):
        return [c for c in self.engine.created if c[0] is PageKind.SERVICE]


# ---------------------------------------------------------------- start-up gate (FN-START)
class TestStartup:
    def test_wipe_failed_quits_without_any_page(self):
        w = World()
        assert w.start.begin(StartupInput("normal", wipe_failed=True)) is GateState.FAILED
        assert ("quit", 1) in w.view.calls and w.engine.created == []

    def test_gate_pending_until_sandbox_verified(self):
        w = World()
        assert w.start.begin(StartupInput("normal")) is GateState.PENDING
        assert [c[0] for c in w.engine.created] == [PageKind.BLANK_CHECK]
        assert w.engine.loads[-1][1] == "about:blank"
        w.ws.select_service(ServiceId.TEAMS)  # refused before the gate
        assert w.service_pages() == []

    def test_gate_passes_and_shows_welcome_first(self):
        w = World()
        assert w.boot() is GateState.PASSED
        assert "show_welcome" in w.view.names() and w.service_pages() == []
        assert w.platform.verified == [(4242, 1)] and "STARTUP_CHECK" in w.audit.types()

    def test_sandbox_missing_quits(self):
        w = World(sandbox_ok=False)
        assert w.boot() is GateState.FAILED
        assert ("quit", 2) in w.view.calls and w.service_pages() == []

    def test_gate_timeout_quits_and_late_event_ignored(self):
        w = World()
        w.start.begin(StartupInput("normal"))
        w.clock.advance(GATE_TIMEOUT_S)
        assert w.start.gate_state() is GateState.FAILED
        w.policy.renderer_started(w.check_page(), 1, 1)
        assert w.start.gate_state() is GateState.FAILED and w.view.calls.count(("quit", 2)) == 1

    def test_previous_session_loads_teams(self):
        w = World()
        w.boot(previous_session_exists=True)
        assert w.page(ServiceId.TEAMS) is not None
        assert (w.page(ServiceId.TEAMS), TEAMS) in w.engine.loads
        assert w.page(ServiceId.OUTLOOK) is not None and w.ws.workspace.active is ServiceId.TEAMS

    def test_no_update_question_at_start(self):
        """The first-start question is gone (owner, 2026-12-19): the daily check is off until turned on in Settings."""
        w = World()
        w.boot()
        assert w.dialogs.total() == 0 and not w.updates.enabled
        w2 = World(settings={"update_opt_in": True})
        w2.boot()
        assert w2.updates.enabled

    def test_invalid_stored_values_are_dropped(self):
        w = World(settings={"suspend_delay_s": "lots"}, profile={"org_site": "x", "org_my": "y"})
        w.boot()
        assert w.ws.settings.suspend_delay_s == 600 and "SETTINGS_CHANGED" in w.audit.types()

    def test_crash_report_offered_after_gate(self):
        w = World()
        w.crash_store.records.append("m365linux 0.1.0\nValueError")
        w.boot()
        assert len(w.dialogs.crash) == 1

    def test_signout_server_failure_reported_on_next_start(self):
        w = World()
        w.boot(signout_server_failed=True)
        assert w.view.messages and w.view.messages[0].title

    def test_snap_camera_and_microphone_notice_is_not_shown_at_start(self):
        w = World()
        w.platform.caps = PlatformCaps("x11", screenshare=True, snap_off=("camera", "audio-record"))
        w.boot()
        assert w.view.messages == []  # it waits for the sign-in (ADR-0019)

    def test_no_snap_message_when_nothing_is_off(self):
        w = World()
        w.boot()
        assert w.view.messages == []


# ---------------------------------------------------------------- workspace (FN-WSC)
class TestWorkspace:
    def signed_in(self, profile=None):
        w = World(profile=profile)
        w.boot()
        w.ws.sign_in()
        teams = w.page(ServiceId.TEAMS)
        assert w.nav(teams, TEAMS, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        w.commit(teams, TEAMS)
        w.clock.run_due()
        return w, teams

    def snap_signed_in(self, profile=None):
        w = World(profile=profile)
        w.platform.caps = PlatformCaps("x11", screenshare=True, snap_off=("camera", "audio-record"))
        w.boot()
        w.ws.sign_in()
        teams = w.page(ServiceId.TEAMS)
        w.nav(teams, TEAMS, typ=NavType.TYPED)
        w.commit(teams, TEAMS)
        return w, teams

    def test_snap_camera_and_microphone_notice_shows_once_after_sign_in(self):
        # The snap sees no camera or microphone while they are off, so Teams never asks for one (ADR-0019).
        w, teams = self.snap_signed_in()
        assert [m.title for m in w.view.messages] == ["Allow access to your camera and microphone"]
        assert w.view.messages[0].action == (
            "In Settings › Apps › M365 Linux, turn on “Use your camera” and “Record audio”, then restart the app."
        )  # the switches' own labels there
        assert w.store.saved_profile[-1].snap_notice_shown
        w.commit(teams, "https://login.microsoftonline.com/common/oauth2/v2.0/authorize")  # signed in again
        w.commit(teams, TEAMS)
        assert len(w.view.messages) == 1

    def test_snap_notice_already_shown_for_this_profile_stays_hidden(self):
        w, _ = self.snap_signed_in(profile={"snap_notice": True})
        assert w.ws.signin_state is SignInState.SIGNED_IN and w.view.messages == []

    def test_sign_in_loads_only_teams(self):
        """D-093: nothing loads in the background; each app signs in (silently) when first opened."""
        w, teams = self.signed_in()
        assert w.ws.signin_state is SignInState.SIGNED_IN
        assert w.page(ServiceId.OUTLOOK) is None
        assert not any(c[0] is PageKind.UTILITY for c in w.engine.created)
        assert ("show_service", ServiceId.TEAMS, teams) in w.view.calls

    def test_clicking_onedrive_starts_the_org_lookup(self):
        w, _ = self.signed_in()
        w.ws.select_service(ServiceId.ONEDRIVE)
        assert any(c[0] is PageKind.UTILITY and c[2] is UtilityPurpose.ORG_LOOKUP for c in w.engine.created)

    def test_turning_on_office_in_app_learns_the_organisation(self):
        """Own-organisation files open in Word/Excel only once its address is known; OneDrive need not be shown."""
        w, _ = self.signed_in()
        w.ws.apply_settings({"office_in_app": False})
        assert not any(c[0] is PageKind.UTILITY for c in w.engine.created)
        w.ws.apply_settings({"office_in_app": True})
        assert any(c[0] is PageKind.UTILITY and c[2] is UtilityPurpose.ORG_LOOKUP for c in w.engine.created)

    def test_org_lookup_confirmed_enables_onedrive(self):
        w, _ = self.signed_in()
        w.ws.select_service(ServiceId.ONEDRIVE)
        lookup = max(p for p in range(101, 200) if w.policy.kind_of(p) is PageKind.UTILITY)
        assert w.nav(lookup, cat.ORG_LOOKUP_URL, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        assert w.nav(lookup, "https://contoso-my.sharepoint.com/personal/u", typ=NavType.REDIRECT) is (
            NavDecisionKind.BLOCK
        )
        w.clock.run_due()
        w.dialogs.orgs[0][1](True)
        assert w.ws.workspace.slots[ServiceId.ONEDRIVE].enabled
        assert w.store.saved_profile[-1].org is not None and lookup in w.engine.closed

    def test_org_lookup_with_own_addresses(self):
        """An organisation on its own addresses (not <t>.sharepoint.com): Microsoft's launcher names OneDrive's,
        then SharePoint's; once confirmed, its documents open in Word."""
        w, _ = self.signed_in()
        w.ws.select_service(ServiceId.ONEDRIVE)
        lookup = max(p for p in range(101, 200) if w.policy.kind_of(p) is PageKind.UTILITY)
        assert w.nav(lookup, cat.ORG_LOOKUP_URL, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        w.commit(lookup, cat.ORG_LOOKUP_URL)
        assert w.nav(lookup, "https://mydocs.contoso.com/personal/u", typ=NavType.REDIRECT) is NavDecisionKind.BLOCK
        w.clock.run_due()
        assert (lookup, cat.ORG_SITE_LOOKUP_URL) in w.engine.loads and w.dialogs.orgs == []
        assert w.nav(lookup, cat.ORG_SITE_LOOKUP_URL, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        w.commit(lookup, cat.ORG_SITE_LOOKUP_URL)
        assert w.nav(lookup, "https://sites.contoso.com/_layouts/15/sharepoint.aspx", typ=NavType.REDIRECT) is (
            NavDecisionKind.BLOCK
        )
        w.clock.run_due()
        w.dialogs.orgs[0][1](True)
        assert w.store.saved_profile[-1].org == OrgHosts("sites.contoso.com", "mydocs.contoso.com")
        teams = w.page(ServiceId.TEAMS)
        doc = "https://sites.contoso.com/:x:/r/sites/team/Budget.xlsx"
        assert w.nav(teams, doc, user=True) is NavDecisionKind.OPEN_IN_SERVICE

    # ------------------------------------------------------------ right-click Download (ADR-0018)
    @staticmethod
    def own():
        return {"org_site": "teamsite.contoso.com", "org_my": "mydocs.contoso.com"}

    def download_helpers(self, w):
        return [p for p in range(101, 300) if w.policy.kind_of(p) is PageKind.UTILITY]

    def test_download_of_an_own_file_on_a_hidden_page(self):
        from m365linux.domain.msg import message

        w, teams = self.signed_in(self.own())
        w.ws.download_link(teams, "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF?e=1")
        helper = self.download_helpers(w)[-1]
        assert w.engine.created[-1] == (PageKind.UTILITY, None, UtilityPurpose.DOWNLOAD)
        assert w.engine.loads[-1] == (helper, "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF?e=1&download=1")
        w.clock.advance(60)  # no file came
        assert helper in w.engine.closed and w.view.messages[-1] == message(MessageKey.LINK_NOT_DOWNLOADED)

    def test_download_on_the_way_outlives_the_timer(self):
        from m365linux.domain.msg import message

        w, teams = self.signed_in(self.own())
        w.ws.download_link(teams, "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF")
        helper = self.download_helpers(w)[-1]
        assert w.policy.admit_download(helper, 9) is True
        w.clock.advance(60)
        assert helper not in w.engine.closed and message(MessageKey.LINK_NOT_DOWNLOADED) not in w.view.messages

    def test_download_of_an_own_folder_opens_its_tab(self):
        w, teams = self.signed_in(self.own())
        folder = "https://mydocs.contoso.com/:f:/g/personal/a_contoso_com/EabcDEF"
        w.ws.download_link(teams, folder)
        assert (w.page(ServiceId.ONEDRIVE), folder) in w.engine.loads

    def test_download_needs_the_organisation(self):
        from m365linux.domain.msg import message

        w, teams = self.signed_in()
        w.ws.download_link(teams, "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF")
        assert w.view.messages[-1] == message(MessageKey.DOWNLOAD_NEEDS_ORG)
        assert all(c[2] is not UtilityPurpose.DOWNLOAD for c in w.engine.created)

    def test_download_of_any_other_link(self):
        w, teams = self.signed_in(self.own())
        w.ws.download_link(teams, "https://example.com/report.pdf")
        w.ws.download_link(teams, "not a link")
        assert w.engine.downloads == [(teams, "https://example.com/report.pdf")]

    def test_org_lookup_timeout_offers_retry(self):
        w, _ = self.signed_in()
        w.ws.select_service(ServiceId.ONEDRIVE)
        w.clock.advance(30)
        from m365linux.domain.msg import message

        assert w.view.messages[-1] == message(MessageKey.ORG_NOT_FOUND)
        assert w.view.actions[-1] is not None and not w.ws.workspace.slots[ServiceId.ONEDRIVE].enabled

    def test_select_twice_no_reload(self):
        w, _teams = self.signed_in()
        loads = len(w.engine.loads)
        w.ws.select_service(ServiceId.TEAMS)
        assert len(w.engine.loads) == loads

    def test_suspend_after_delay_never_teams(self):
        w, _ = self.signed_in(profile=None)
        w.ws.apply_settings({"suspend_delay_s": 60})
        w.ws.select_service(ServiceId.WORD)
        word = w.page(ServiceId.WORD)
        w.ws.select_service(ServiceId.TEAMS)
        w.clock.advance(60 + TICK_S)
        assert (word, True) in w.engine.lifecycle
        assert all(p != w.page(ServiceId.TEAMS) for p, _ in w.engine.lifecycle)

    def test_offline_and_retry(self):
        w, teams = self.signed_in()
        w.policy.load_finished(teams, LoadResult.NETWORK_ERROR)
        assert ("show_offline", ServiceId.TEAMS) in w.view.calls
        loads = len(w.engine.loads)
        w.ws.retry(ServiceId.TEAMS)
        assert len(w.engine.loads) == loads + 1 and not w.ws.workspace.slots[ServiceId.TEAMS].offline

    def test_handoff_into_unloaded_word_loads_document_directly(self):
        w, _teams = self.signed_in()
        doc = "https://word.cloud.microsoft/open/x"
        w.ws.open_in_service(ServiceId.WORD, parse_url(doc), None)
        word = w.page(ServiceId.WORD)
        word_loads = [u for p, u in w.engine.loads if p == word]
        assert word_loads == [doc]  # no start page first
        assert w.nav(word, doc, typ=NavType.TYPED) is NavDecisionKind.ALLOW

    def test_compose_opens_outlook(self):
        w, _ = self.signed_in()
        w.ws.open_in_service(ServiceId.OUTLOOK, None, MailFields(to=("anna@contoso.com",)))
        outlook = w.page(ServiceId.OUTLOOK)
        assert any(p == outlook and "anna" in u for p, u in w.engine.loads)

    def test_sign_out_order_marker_freeze_signout_restart(self):
        w, teams = self.signed_in()
        w.ws.sign_out()
        assert w.files.markers[0] == PATHS.wipe_marker and w.policy.frozen
        assert teams in w.engine.closed
        signout_page, url = w.engine.loads[-1]
        assert url == cat.sign_out_url() and w.policy.kind_of(signout_page) is PageKind.UTILITY
        assert w.restart.count == 0
        w.policy.load_finished(signout_page, LoadResult.OK)
        assert w.restart.count == 1

    def test_sign_out_marker_failure_keeps_services_closed(self):
        w = World(marker_ok=False)
        w.boot()
        w.ws.sign_in()
        w.ws.sign_out()
        from m365linux.domain.msg import message

        assert w.restart.count == 0 and w.policy.frozen
        assert w.view.messages[-1] == message(MessageKey.WIPE_NOT_DONE)
        loads = len(w.engine.loads)
        w.ws.select_service(ServiceId.TEAMS)
        assert len(w.engine.loads) == loads  # services stay closed

    def test_wipe_offline_restarts(self):
        w, _ = self.signed_in()
        w.ws.wipe_offline()
        assert w.restart.count == 1 and w.files.markers[-1].endswith(".signout-failed")

    def test_settings_effects(self):
        w, _ = self.signed_in()
        w.ws.apply_settings({"notifications": False, "autostart": True, "visible": ["teams", "outlook"]})
        assert w.notify.enabled[-1] is False and w.platform.autostart == [True]
        assert w.page(ServiceId.WORD) is None and "SETTINGS_CHANGED" in w.audit.types()

    def test_revoke_permission_persists(self):
        w, teams = self.signed_in()
        w.policy.decide_permission(teams, 1, "https://teams.microsoft.com", PermissionType.MIC)
        w.clock.run_due()
        w.dialogs.permission[0][3](True, True)
        assert w.store.saved_profile[-1].remembered.entries
        w.ws.revoke_permission("https://teams.microsoft.com", PermissionType.MIC)
        assert not w.store.saved_profile[-1].remembered.entries

    def test_commands(self):
        w, teams = self.signed_in()
        assert w.ws.is_shown(teams)
        w.ws.show_window()
        w.ws.quit()
        assert ("bring_to_front",) in w.view.calls and ("quit", 0) in w.view.calls
        w.ws.report_crash()  # nothing recorded → no dialog
        assert w.dialogs.crash == []


@pytest.mark.parametrize("key", [MessageKey.WIPE_FAILED, MessageKey.SANDBOX_MISSING])
def test_start_failure_messages_render(key):
    from m365linux.domain.msg import message

    assert message(key).what
