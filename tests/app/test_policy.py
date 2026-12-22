"""MOD-POLC — policy coordinator (FN-POLC-01…11): synchronous rule, fail closed, follow-ups, asks, routing."""

from __future__ import annotations

import pytest

from m365linux.app import policy as policy_mod
from m365linux.app.policy import DENY_COOLDOWN_S, PolicyCoordinator
from m365linux.domain import catalogue as cat
from m365linux.domain import nav
from m365linux.domain.types import (
    CommitEvent,
    FrameKind,
    LoadResult,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    NewWindowEvent,
    OrgHosts,
    PageKind,
    PermDecisionKind,
    PermissionType,
    ServiceId,
    UtilityPurpose,
    WindowDecisionKind,
)

from .fakes import (
    FakeAudit,
    FakeBrowser,
    FakeClock,
    FakeDialogs,
    FakeEngine,
    FakeHooks,
    FakePlatform,
    FakeView,
    RecordingOwner,
)

TEAMS = "https://teams.microsoft.com/v2/"
TEAMS_ORIGIN = "https://teams.microsoft.com"
EXAMPLE = "https://example.com/x"
FP = "5e3ce6c0-2b1f-4285-8d4b-75ee78787346"
AUTH = f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id={FP}"
ORG = OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")


class Rig:
    def __init__(self) -> None:
        self.engine = FakeEngine()
        self.view = FakeView()
        self.dialogs = FakeDialogs()
        self.audit = FakeAudit()
        self.browser = FakeBrowser()
        self.clock = FakeClock()
        self.hooks = FakeHooks()
        self.owner = RecordingOwner()
        self.p = PolicyCoordinator(self.engine, self.view, self.dialogs, self.audit, self.browser, self.clock)
        self.p.set_hooks(self.hooks)
        self.p.set_caps(FakePlatform().capabilities())

    def teams(self, shown: bool = True, committed: bool = True) -> int:
        page = self.p.create_page(PageKind.SERVICE, self.owner, ServiceId.TEAMS)
        if committed:
            self.p.page_committed(page, CommitEvent(TEAMS, FrameKind.MAIN))
        if shown:
            self.hooks.shown.add(page)
        return page

    def nav(self, page, url, typ=NavType.LINK, user=False, frame=FrameKind.MAIN):
        return self.p.decide_navigation(page, NavigationEvent(url, frame, typ, user))


@pytest.fixture
def rig() -> Rig:
    return Rig()


# ---------------------------------------------------------------- synchronous rule (03 §2.3)
class TestSynchronousRule:
    def test_decision_does_nothing_but_schedule(self, rig):
        page = rig.teams()
        before = (len(rig.browser.opened), len(rig.audit.events), len(rig.view.messages), rig.dialogs.total())
        assert rig.nav(page, EXAMPLE, user=True) is NavDecisionKind.OPEN_IN_BROWSER
        after = (len(rig.browser.opened), len(rig.audit.events), len(rig.view.messages), rig.dialogs.total())
        assert before == after  # no port call other than ClockPort.schedule
        rig.clock.run_due()
        assert rig.browser.opened == [EXAMPLE]
        assert "LINK_TO_BROWSER" in rig.audit.types()

    def test_failing_core_fails_closed(self, rig, monkeypatch):
        page = rig.teams()

        def boom(*a, **k):
            raise RuntimeError("bug")

        monkeypatch.setattr(policy_mod.nav, "decide_navigation", boom)
        assert rig.nav(page, TEAMS, user=True) is NavDecisionKind.BLOCK
        rig.clock.run_due()
        assert "NAV_BLOCKED" in rig.audit.types()

    def test_unknown_page_blocks(self, rig):
        assert rig.nav(999, TEAMS) is NavDecisionKind.BLOCK
        assert rig.p.decide_new_window(999, NewWindowEvent("about:blank", True)) is WindowDecisionKind.BLOCK
        assert rig.p.decide_permission(999, 1, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.DENY
        assert rig.p.admit_download(999, 1) is False
        assert rig.p.allow_engine_dialog(999) is False

    def test_audit_failure_never_breaks_decisions(self, rig):
        rig.audit.fail = True
        page = rig.teams()
        assert rig.nav(page, "file:///etc/passwd", user=True) is NavDecisionKind.BLOCK
        rig.clock.run_due()  # write fails, logged, no exception


# ---------------------------------------------------------------- follow-ups
class TestFollowUps:
    def test_chat_link_through_teams_safe_links_page_reaches_the_browser_unchanged(self, rig):
        """Teams opens chat links via its Safe Links page; its long URL (target + base64 context) was blocked."""
        page = rig.teams()
        safe = ("https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html"
                "?url=https%3A%2F%2Fexample.com%2Fa%3Fb%3Dc&locale=en-us&dest=https%3A%2F%2Fteams.microsoft.com"
                "%2Fv2%2F&pc=" + "eyJ0ZW5hbnQiOiJ4In0+/=" * 150)  # fmt: skip
        assert len(safe) > 3000
        assert rig.p.decide_new_window(page, NewWindowEvent(safe, True)) is WindowDecisionKind.OPEN_IN_BROWSER
        rig.clock.run_due()
        assert rig.browser.opened == [safe] and "LINK_TO_BROWSER" in rig.audit.types()
        # The same length anywhere else is still refused (hand-off limit, FR-F7-23).
        other = "https://example.com/?pc=" + "a" * 3000
        assert rig.p.decide_new_window(page, NewWindowEvent(other, True)) is WindowDecisionKind.BLOCK

    def test_browser_failure_shows_message_and_no_link_audit(self, rig):
        rig.browser.ok = False
        page = rig.teams()
        rig.nav(page, EXAMPLE, user=True)
        rig.clock.run_due()
        assert rig.view.messages and "LINK_TO_BROWSER" not in rig.audit.types()

    def test_open_in_service_goes_through_hooks_after_return(self, rig):
        page = rig.teams()
        assert rig.nav(page, "https://outlook.office.com/mail/", user=True) is NavDecisionKind.OPEN_IN_SERVICE
        assert rig.hooks.opened == []
        rig.clock.run_due()
        assert rig.hooks.opened[0][0] is ServiceId.OUTLOOK

    def test_service_logout_runs_the_apps_sign_out_after_return(self, rig):
        page = rig.teams()
        logout = "https://login.microsoftonline.com/common/oauth2/v2.0/logout"
        assert rig.nav(page, logout, typ=NavType.OTHER) is NavDecisionKind.SIGN_OUT
        assert rig.hooks.sign_outs == 0 and not rig.dialogs.sign_outs  # never inside the engine call
        rig.clock.run_due()
        assert rig.hooks.sign_outs == 0 and len(rig.dialogs.sign_outs) == 1  # asks first: content can trigger it
        rig.dialogs.sign_outs[0](True)
        assert rig.hooks.sign_outs == 1

    def test_declined_sign_out_changes_nothing(self, rig):
        page = rig.teams()
        rig.nav(page, "https://login.microsoftonline.com/common/oauth2/v2.0/logout", typ=NavType.OTHER)
        rig.clock.run_due()
        rig.dialogs.sign_outs[0](False)
        assert rig.hooks.sign_outs == 0

    def test_follow_up_dropped_when_page_closed_meanwhile(self, rig):
        page = rig.teams()
        rig.nav(page, "https://outlook.office.com/mail/", user=True)
        rig.p.close_page(page)
        rig.clock.run_due()
        assert rig.hooks.opened == []

    def test_mailto_composes_in_outlook(self, rig):
        page = rig.teams()
        assert rig.nav(page, "mailto:anna@contoso.com?subject=Hi", user=True) is NavDecisionKind.COMPOSE_MAIL
        rig.clock.run_due()
        svc, url, mail = rig.hooks.opened[0]
        assert svc is ServiceId.OUTLOOK and url is None and mail is not None and mail.to == ("anna@contoso.com",)

    def test_org_candidate_routed_to_utility_owner(self, rig):
        owner = RecordingOwner()
        page = rig.p.create_page(PageKind.UTILITY, owner, purpose=UtilityPurpose.ORG_LOOKUP)
        rig.p.app_load(page, "https://www.office.com/")
        # Only the catalogue's fixed lookup address is accepted as the app-started target.
        assert rig.nav(page, "https://www.office.com/", typ=NavType.TYPED) is NavDecisionKind.BLOCK
        rig.p.app_load(page, cat.ORG_LOOKUP_URL)
        assert rig.nav(page, cat.ORG_LOOKUP_URL, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        r = rig.nav(page, "https://contoso-my.sharepoint.com/personal/u", typ=NavType.REDIRECT)
        assert r is NavDecisionKind.BLOCK
        rig.clock.run_due()
        assert "org_candidate" in owner.names()


# ---------------------------------------------------------------- loads and tokens
class TestLoads:
    def test_app_load_only_for_typed_navigation(self, rig):
        page = rig.p.create_page(PageKind.SERVICE, rig.owner, ServiceId.TEAMS)
        rig.p.app_load(page, AUTH)
        assert rig.engine.loads[-1] == (page, AUTH)
        # A script navigation to the same URL can't use the app-start token…
        assert rig.nav(page, AUTH, typ=NavType.LINK) is NavDecisionKind.BLOCK
        rig.p.app_load(page, AUTH)
        # …the app's own (TYPED) load can.
        assert rig.nav(page, AUTH, typ=NavType.TYPED) is NavDecisionKind.ALLOW

    def test_app_load_unknown_page(self, rig):
        with pytest.raises(ValueError):
            rig.p.app_load(5, TEAMS)


# ---------------------------------------------------------------- popups
class TestPopups:
    def test_popup_lifecycle(self, rig):
        page = rig.teams()
        assert rig.p.decide_new_window(page, NewWindowEvent("about:blank", True)) is WindowDecisionKind.OPEN_POPUP
        popup = rig.p.open_popup(page)
        assert popup is not None and popup in rig.p.popups_of(page)
        assert rig.nav(popup, AUTH, typ=NavType.LINK) is NavDecisionKind.ALLOW
        assert "show_popup" not in rig.view.names()  # hidden until commit
        rig.p.page_committed(popup, CommitEvent(AUTH, FrameKind.MAIN))
        assert ("show_popup", popup, "login.microsoftonline.com") in rig.view.calls

    def test_blank_popup_closed_after_timeout(self, rig):
        page = rig.teams()
        rig.p.decide_new_window(page, NewWindowEvent("", True))
        popup = rig.p.open_popup(page)
        rig.clock.advance(nav.POPUP_BLANK_TIMEOUT_S)
        assert popup in rig.engine.closed and "POPUP_CLOSED" in rig.audit.types()

    def test_closing_opener_closes_popups(self, rig):
        page = rig.teams()
        rig.p.decide_new_window(page, NewWindowEvent("about:blank", True))
        popup = rig.p.open_popup(page)
        rig.p.close_page(page)
        assert popup in rig.engine.closed and page in rig.engine.closed
        assert ("closed", page) in rig.owner.events

    def test_automatic_popup_blocked(self, rig):
        page = rig.teams()
        assert rig.p.decide_new_window(page, NewWindowEvent("about:blank", False)) is WindowDecisionKind.BLOCK
        assert rig.p.open_popup(page) is None


# ---------------------------------------------------------------- permissions
class TestPermissions:
    def test_hidden_page_never_asks(self, rig):
        page = rig.teams(shown=False)
        assert rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.DENY

    def test_notifications_granted_even_hidden(self, rig):  # D-077
        page = rig.teams(shown=False)
        assert rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.NOTIFICATIONS) is PermDecisionKind.GRANT

    def test_ask_merge_answer_and_remember(self, rig):
        page = rig.teams()
        changed = []
        rig.p.set_remembered(rig.p.remembered, changed.append)
        assert rig.p.decide_permission(page, 7, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.ASK
        assert rig.p.decide_permission(page, 7, TEAMS_ORIGIN, PermissionType.CAMERA) is PermDecisionKind.ASK
        assert rig.dialogs.permission == []  # shown only after return
        rig.clock.run_due()
        assert len(rig.dialogs.permission) == 1
        _, ptypes, host, answer = rig.dialogs.permission[0]
        assert ptypes == {PermissionType.MIC, PermissionType.CAMERA} and host == "teams.microsoft.com"
        answer(True, True)
        assert rig.engine.answers == [(page, 7, True)] and changed
        assert rig.p.decide_permission(page, 8, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.GRANT

    def test_duplicate_and_cooldown(self, rig):
        page = rig.teams()
        rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.MIC)
        assert rig.p.decide_permission(page, 2, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.DENY
        rig.clock.run_due()
        rig.dialogs.permission[0][3](False, False)
        assert rig.p.decide_permission(page, 3, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.DENY
        rig.clock.t += DENY_COOLDOWN_S + 1
        assert rig.p.decide_permission(page, 4, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.ASK

    def test_one_question_at_a_time(self, rig):
        page = rig.teams()
        rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.MIC)
        rig.p.decide_permission(page, 2, TEAMS_ORIGIN, PermissionType.SCREEN)
        rig.clock.run_due()
        assert len(rig.dialogs.permission) == 1
        rig.dialogs.permission[0][3](False, False)
        rig.clock.run_due()
        assert len(rig.dialogs.permission) == 2

    def test_page_closed_denies_pending_ask(self, rig):
        page = rig.teams()
        rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.MIC)
        rig.clock.run_due()
        rig.p.close_page(page)
        assert (page, 1, False) in rig.engine.answers and rig.dialogs.dismissed
        rig.dialogs.permission[0][3](True, True)  # late answer is ignored
        assert (page, 1, True) not in rig.engine.answers

    def test_screen_share_unavailable(self, rig):
        rig.p.set_caps(FakePlatform(screenshare=False).capabilities())
        page = rig.teams()
        assert rig.p.decide_permission(page, 1, TEAMS_ORIGIN, PermissionType.SCREEN) is PermDecisionKind.DENY
        rig.clock.run_due()
        assert rig.view.messages

    def test_non_service_pages_and_bad_origins_denied(self, rig):
        util = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.SIGN_OUT)
        assert rig.p.decide_permission(util, 1, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.DENY
        page = rig.teams()
        assert rig.p.decide_permission(page, 2, "https://evil.example", PermissionType.MIC) is PermDecisionKind.DENY
        assert rig.p.decide_permission(page, 3, "not a url", PermissionType.MIC) is PermDecisionKind.DENY
        assert rig.p.decide_permission(page, 4, TEAMS_ORIGIN, PermissionType.CLIPBOARD_RW) is PermDecisionKind.DENY


# ---------------------------------------------------------------- certificate, downloads, dialogs
class TestOtherDecisions:
    def test_certificate_always_rejected_message_debounced(self, rig):
        page = rig.teams()
        assert rig.p.decide_certificate(page, "teams.microsoft.com") is False
        assert rig.p.decide_certificate(page, "teams.microsoft.com") is False
        rig.clock.run_due()
        assert len(rig.view.messages) == 1 and rig.audit.types().count("CERT_ERROR") == 2

    def test_certificate_error_of_a_background_request_shows_no_message(self, rig):
        # Office's hidden network probe (config.fp.measure.office.com) failed with a message; Chrome shows none.
        page = rig.teams()
        assert rig.p.decide_certificate(page, "config.fp.measure.office.com", main_frame=False) is False
        rig.clock.run_due()
        assert rig.view.messages == [] and rig.audit.types().count("CERT_ERROR") == 1

    def test_downloads_only_from_service_pages(self, rig):
        page = rig.teams()
        staged = []

        class Sink:
            def on_staged(self, rid, path, name):
                staged.append((rid, path, name))

            def refuse(self, rid, path):
                staged.append(("refuse", rid, path))

            def cancel_all(self):
                staged.append("cancel_all")

        rig.p.set_downloads(Sink())
        assert rig.p.admit_download(page, 5) is True
        rig.p.download_staged(5, "/stage/5/f.pdf", "f.pdf")
        assert staged == [(5, "/stage/5/f.pdf", "f.pdf")]
        rig.p.download_staged(6, "/stage/6/x", "x")  # never admitted: cancelled and deleted
        assert rig.engine.cancelled == [6] and staged[-1] == ("refuse", 6, "/stage/6/x")
        util = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.SIGN_OUT)
        assert rig.p.admit_download(util, 7) is False

    def test_download_helper_page(self, rig):  # ADR-0018: admitted, and closed once its file is done
        staged = []

        class Sink:
            def on_staged(self, rid, path, name):
                staged.append((rid, name))

            def refuse(self, rid, path):
                staged.append(("refuse", rid))

            def cancel_all(self):
                pass

        rig.p.set_downloads(Sink())
        helper = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.DOWNLOAD)
        lookup = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.ORG_LOOKUP)
        assert rig.p.admit_download(lookup, 1) is False
        assert rig.p.admit_download(helper, 2) is True
        assert rig.p.close_unless_downloading(helper) is False  # its file is on the way
        rig.p.download_staged(2, "/stage/2/download", "Deck.pptx")
        assert staged == [(2, "Deck.pptx")] and helper in rig.engine.closed

        failed = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.DOWNLOAD)
        assert rig.p.admit_download(failed, 3) is True
        rig.p.download_failed(3)
        assert failed in rig.engine.closed and rig.p.close_unless_downloading(failed) is False  # already gone

        idle = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.DOWNLOAD)
        assert rig.p.close_unless_downloading(idle) is True and idle in rig.engine.closed
        assert rig.p.close_unless_downloading(lookup) is False  # only download helpers

        page = rig.teams()
        assert rig.p.admit_download(page, 4) is True
        rig.p.download_failed(4)
        assert page not in rig.engine.closed  # a service page stays

    def test_plain_download_of_a_link(self, rig):  # ADR-0018: what "Save link" did
        page = rig.teams()
        rig.p.download(page, "https://example.com/report.pdf")
        rig.p.download(999, "https://example.com/x.pdf")  # unknown page: nothing
        assert rig.engine.downloads == [(page, "https://example.com/report.pdf")]

    def test_engine_dialogs_only_on_visible_service_pages(self, rig):
        shown, hidden = rig.teams(), rig.teams(shown=False)
        assert rig.p.allow_engine_dialog(shown) is True
        assert rig.p.allow_engine_dialog(hidden) is False


# ---------------------------------------------------------------- routing, freeze, audit redaction
class TestRoutingAndFreeze:
    def test_routes_events_to_owner(self, rig):
        page = rig.teams()
        rig.p.load_finished(page, LoadResult.NETWORK_ERROR)
        rig.p.renderer_started(page, 42, 1000)
        assert ("load_finished", page, LoadResult.NETWORK_ERROR) in rig.owner.events
        assert ("renderer_started", page, 42, 1000) in rig.owner.events
        assert rig.hooks.observations  # service commits reach the workspace

    def test_freeze_closes_everything_but_keep(self, rig):
        a, b = rig.teams(), rig.teams()
        rig.p.decide_permission(a, 1, TEAMS_ORIGIN, PermissionType.MIC)
        keep = rig.p.create_page(PageKind.UTILITY, rig.owner, purpose=UtilityPurpose.SIGN_OUT)
        rig.p.freeze(keep=keep)
        assert a in rig.engine.closed and b in rig.engine.closed and keep not in rig.engine.closed
        assert (a, 1, False) in rig.engine.answers and rig.p.frozen
        assert rig.nav(a, TEAMS) is NavDecisionKind.BLOCK
        with pytest.raises(RuntimeError):
            rig.p.create_page(PageKind.SERVICE, rig.owner, ServiceId.TEAMS)

    def test_org_hosts_hidden_in_audit(self, rig):
        rig.p.set_context(ORG, office_in_app=False)
        page = rig.p.create_page(PageKind.SERVICE, rig.owner, ServiceId.SHAREPOINT)
        rig.p.page_committed(page, CommitEvent("https://contoso.sharepoint.com/", FrameKind.MAIN))
        rig.nav(page, "https://contoso.sharepoint.com/:w:/r/x.docx", user=True)  # Browser setting → link out
        rig.clock.run_due()
        hosts = {e.host for e in rig.audit.events}
        assert "contoso.sharepoint.com" not in hosts and "<org>" in hosts


class TestRemainingPaths:
    def test_new_window_to_browser_and_service(self, rig):
        page = rig.teams()
        assert rig.p.decide_new_window(page, NewWindowEvent(EXAMPLE, True)) is WindowDecisionKind.OPEN_IN_BROWSER
        k = rig.p.decide_new_window(page, NewWindowEvent("https://outlook.office.com/mail/", True))
        assert k is WindowDecisionKind.OPEN_IN_SERVICE
        rig.clock.run_due()
        assert rig.browser.opened == [EXAMPLE] and rig.hooks.opened[0][0] is ServiceId.OUTLOOK

    def test_handoff_load_marks_click_for_exact_url(self, rig):
        from m365linux.domain.url import parse_url

        doc = "https://contoso-my.sharepoint.com/personal/u/Documents/plan.docx"
        rig.p.set_context(ORG, office_in_app=True)
        word = rig.p.create_page(PageKind.SERVICE, rig.owner, ServiceId.WORD)
        rig.p.handoff_load(word, parse_url(doc))
        assert rig.engine.loads[-1] == (word, doc)
        assert rig.nav(word, doc, typ=NavType.TYPED) is NavDecisionKind.ALLOW
        with pytest.raises(ValueError):
            rig.p.handoff_load(999, parse_url(doc))

    def test_popup_engine_dialog_only_after_signin_commit(self, rig):
        page = rig.teams()
        rig.p.decide_new_window(page, NewWindowEvent("about:blank", True))
        popup = rig.p.open_popup(page)
        assert rig.p.allow_engine_dialog(popup) is False
        rig.nav(popup, AUTH)
        rig.p.page_committed(popup, CommitEvent(AUTH, FrameKind.MAIN))
        assert rig.p.allow_engine_dialog(popup) is True
        assert rig.p.kind_of(popup) is PageKind.POPUP and rig.p.service_of(page) is ServiceId.TEAMS

    def test_misc_routing(self, rig):
        page = rig.teams()
        rig.p.set_lifecycle(page, True)
        rig.p.set_lifecycle(999, True)
        assert rig.engine.lifecycle == [(page, True)]
        rig.p.notification_clicked(ServiceId.OUTLOOK)
        assert rig.hooks.opened[-1] == (ServiceId.OUTLOOK, None, None)
        rig.p.security_key_prompt(True)
        assert "SECURITY_KEY_PROMPT" in rig.audit.types()
        rig.p.page_closed(page)
        assert page in rig.engine.closed

    def test_register_page_validation(self, rig):
        page = rig.teams()
        with pytest.raises(ValueError):
            rig.p.register_page(page, PageKind.SERVICE, rig.owner, ServiceId.TEAMS)
        with pytest.raises(ValueError):
            rig.p.register_page(500, PageKind.POPUP, rig.owner, opener=999)
