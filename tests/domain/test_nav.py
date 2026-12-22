"""MOD-NAV — gatekeeper tests (08 FN-NAV-02 minimum list + REV-008 amendments + D-074)."""

import random
from dataclasses import replace
from urllib.parse import quote

import pytest

from m365linux.domain import catalogue as cat
from m365linux.domain.nav import (
    TOKEN_TTL_S,
    decide_navigation,
    decide_new_window,
    mark_app_start,
    mark_handoff,
    new_page_state,
    observe_commit,
    popup_timeout,
    should_show_popup,
)
from m365linux.domain.types import (
    AuditType,
    CommitEvent,
    FrameKind,
    NavContext,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    NewWindowEvent,
    OrgHosts,
    PageKind,
    PopupPhase,
    ServiceId,
    UtilityPurpose,
    WindowDecisionKind,
)
from m365linux.domain.url import parse_url

ALLOW, BLOCK = NavDecisionKind.ALLOW, NavDecisionKind.BLOCK
BROWSER, IN_SERVICE, COMPOSE = (NavDecisionKind.OPEN_IN_BROWSER, NavDecisionKind.OPEN_IN_SERVICE,
                                NavDecisionKind.COMPOSE_MAIL)  # fmt: skip
ORG = OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")
APP = NavContext(ORG, office_in_app=True, now=0.0)
BRW = NavContext(ORG, office_in_app=False, now=0.0)
FP = "5e3ce6c0-2b1f-4285-8d4b-75ee78787346"
AUTH = f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id={FP}&scope=openid"
AUTH_3P = (
    "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=11111111-2222-3333-4444-555555555555"
)
TEAMS = "https://teams.microsoft.com/v2/"
DOC = "https://contoso-my.sharepoint.com/personal/u/Documents/plan.docx"
EXAMPLE = "https://example.com/page"
NESTED = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"  # an app embedded in Teams (nested app authentication)
OUTLOOK_FP = "9199bf20-a13f-4107-85dc-02114787ef48"


def brokered(prompt="none", broker=FP, back="https://teams.microsoft.com/v2", redirect="brk-multihub://m365.cloud.microsoft/"):
    """A sign-in for an embedded app, brokered by its host app (the parameters Teams' own script sends)."""
    q = f"client_id={NESTED}&redirect_uri={quote(redirect, safe='')}"
    q += f"&brk_client_id={broker}&brk_redirect_uri={quote(back, safe='')}"
    q += f"&prompt={prompt}" if prompt else ""
    return "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?" + q


def ev(url, typ=NavType.LINK, user=False, frame=FrameKind.MAIN):
    return NavigationEvent(url, frame, typ, user)


def go(state, url, typ=NavType.LINK, user=False, frame=FrameKind.MAIN, ctx=APP):
    return decide_navigation(ev(url, typ, user, frame), state, ctx)


def commit(state, url, frame=FrameKind.MAIN):
    return observe_commit(state, CommitEvent(url, frame))[0]


def service_page(sid=ServiceId.TEAMS, at=TEAMS):
    return commit(new_page_state(PageKind.SERVICE, sid), at)


# ---------------------------------------------------------------- FN-NAV-01
class TestNewPageState:
    def test_kinds(self):
        assert new_page_state(PageKind.SERVICE, ServiceId.TEAMS).service is ServiceId.TEAMS
        assert new_page_state(PageKind.POPUP, None, ServiceId.TEAMS).popup_phase is PopupPhase.BLANK
        assert new_page_state(PageKind.BLANK_CHECK, None).service is None
        assert new_page_state(PageKind.UTILITY, None, purpose=UtilityPurpose.SIGN_OUT).purpose

    @pytest.mark.parametrize("args", [
        (PageKind.POPUP, None), (PageKind.UTILITY, None), (PageKind.SERVICE, None),
        (PageKind.BLANK_CHECK, ServiceId.TEAMS), (PageKind.SERVICE, ServiceId.TEAMS, ServiceId.TEAMS),
    ])  # fmt: skip
    def test_inconsistent(self, args):
        with pytest.raises(ValueError):
            new_page_state(*args)


# ---------------------------------------------------------------- Office's file menu inside a frame (owner 2026-12-22)
class TestOfficeFileMenu:
    DL = "https://contoso-my.sharepoint.com/personal/u/_layouts/15/download.aspx?UniqueId=1f2e3d4c-0000-4000-8000-000000000000"
    XL = "https://contoso-my.sharepoint.com/personal/u/Documents/Book%201.xlsx"
    DESKTOP = f"ms-excel:ofe|or|TEAMS-WEB.x|cid|8953f589|ct|1797932410660|u|{XL}"

    def test_download_a_copy_downloads_in_the_frame(self):
        # Excel inside Teams: "Download a copy" loads the organisation's download.aspx in its frame, which gets the
        # file; before, the click opened OneDrive instead and nothing was downloaded.
        assert go(service_page(), self.DL, user=True, frame=FrameKind.SUB).decision.kind is ALLOW

    def test_download_page_of_another_site_is_not_special(self):
        r = go(service_page(), self.DL.replace("contoso-my", "evil"), user=True, frame=FrameKind.SUB)
        assert r.decision.kind is not IN_SERVICE

    @pytest.mark.parametrize("frame", [FrameKind.SUB, FrameKind.MAIN])
    def test_open_in_desktop_app_opens_the_file_in_its_tab(self, frame):
        r = go(service_page(), self.DESKTOP, user=True, frame=frame)
        assert r.decision.kind is IN_SERVICE and r.decision.target_service is ServiceId.EXCEL
        assert r.decision.url == self.XL + "?web=1"  # SharePoint's web app, not the file itself

    def test_open_in_desktop_app_as_the_engine_reports_it(self):
        # QtWebEngine hands the link over fully encoded: separators as %7C, spaces in the file name as %20.
        url = "ms-excel:ofe%7Cor%7CTEAMS-WEB.x%7Ccid%7Cabc%7Cu%7C" + self.XL
        r = go(service_page(), url, user=True, frame=FrameKind.SUB)
        assert r.decision.kind is IN_SERVICE and r.decision.url == self.XL + "?web=1"

    def test_open_in_desktop_app_goes_to_the_browser_when_office_opens_there(self):
        r = go(service_page(), self.DESKTOP, user=True, frame=FrameKind.SUB, ctx=BRW)
        assert r.decision.kind is BROWSER

    @pytest.mark.parametrize("url", [
        DESKTOP.replace("contoso-my", "evil"),  # not the organisation's file
        "ms-excel:ofe|u|javascript:alert(1)",
        "ms-excel:ofe|https://contoso-my.sharepoint.com/a.xlsx",  # no |u| field
        "ms-teams:ofe|u|https://contoso-my.sharepoint.com/a.xlsx",  # not an Office app
    ])  # fmt: skip
    def test_other_desktop_links_stay_blocked(self, url):
        assert go(service_page(), url, user=True, frame=FrameKind.SUB).decision.kind is BLOCK

    def test_handed_off_file_may_pass_sharepoint_sign_in_redirect(self):
        # The file address handed to the Excel tab first redirects to SharePoint's own sign-in step on the same
        # organisation host: a server redirect in the app's own hand-off, not a click (was: page left black).
        url = self.XL + "?web=1"
        excel = service_page(ServiceId.EXCEL, "https://excel.cloud.microsoft/")
        r = go(mark_handoff(excel, parse_url(url), now=0.0), url, NavType.TYPED)
        assert r.decision.kind is ALLOW
        # a server redirect comes before the page commits
        r = go(r.state, "https://contoso-my.sharepoint.com/personal/u/_layouts/15/Authenticate.aspx?Source=x",
               NavType.REDIRECT, user=True)  # fmt: skip
        assert r.decision.kind is ALLOW

    def test_clicked_link_to_a_sharepoint_page_still_opens_sharepoint(self):
        excel = service_page(ServiceId.EXCEL, self.XL)
        r = go(excel, "https://contoso-my.sharepoint.com/personal/u/_layouts/15/Authenticate.aspx", user=True)
        assert r.decision.kind is IN_SERVICE

    def test_desktop_link_needs_a_click(self):
        assert go(service_page(), self.DESKTOP, user=False, frame=FrameKind.SUB).decision.kind is BLOCK


# ---------------------------------------------------------------- sign-in
class TestTeamsCalendarFrame:
    CAL = "https://outlook.office.com/hosted/calendar/teams?client=teams"

    def test_clicked_calendar_frame_stays_in_teams(self):
        # Teams' Calendar loads Outlook's hosted calendar in a frame after a click: it must not move to Outlook.
        r = go(service_page(), self.CAL, user=True, frame=FrameKind.SUB)
        assert r.decision.kind is ALLOW

    def test_outlook_link_in_teams_main_page_still_opens_outlook(self):
        r = go(service_page(), "https://outlook.office.com/mail/", user=True)
        assert r.decision.kind is IN_SERVICE and r.decision.target_service is ServiceId.OUTLOOK


class TestSignIn:
    def test_app_start_full_sequence(self):
        s = new_page_state(PageKind.SERVICE, ServiceId.TEAMS)
        s = mark_app_start(s, parse_url(TEAMS), now=0.0)
        r = go(s, TEAMS, NavType.TYPED, user=True)
        assert r.decision.kind is ALLOW and r.state.chain_app_started and not r.state.chain_click
        r = go(r.state, AUTH, NavType.REDIRECT)
        assert r.decision.kind is ALLOW
        s = commit(r.state, AUTH)
        assert s.signin_session
        for url, typ in [("https://login.microsoftonline.com/common/login", NavType.FORM),
                         ("https://login.microsoftonline.com/common/SAS/ProcessAuth", NavType.FORM),
                         ("https://login.microsoft.com/common/bridge/fido", NavType.FORM),  # passkey step
                         ("https://login.microsoftonline.com/common/kmsi", NavType.FORM),
                         ("https://login.microsoftonline.com/kmsi", NavType.FORM)]:  # "Stay signed in?" posts to the root
            r = go(s, url, typ, user=True)
            assert r.decision.kind is ALLOW, url
            s = commit(r.state, url)
            assert s.signin_session
        r = go(s, TEAMS, NavType.FORM, user=False)
        assert r.decision.kind is ALLOW
        assert not commit(r.state, TEAMS).signin_session

    def test_cancelled_authorize_leaves_no_session(self):
        s = mark_app_start(new_page_state(PageKind.SERVICE, ServiceId.TEAMS), parse_url(TEAMS), now=0.0)
        r = go(s, TEAMS, NavType.TYPED, user=True)
        r = go(r.state, AUTH, NavType.REDIRECT)
        assert not r.state.signin_session  # only a commit starts the session

    def test_expiry_service_redirect(self):  # UC-12
        s = service_page()
        r = go(s, AUTH, NavType.REDIRECT)
        assert r.decision.kind is ALLOW
        s = commit(r.state, AUTH)
        assert s.signin_session  # user can finish the steps (chain_signin_allowed)
        assert go(s, "https://login.microsoftonline.com/common/login", NavType.FORM, True).decision.kind is ALLOW

    def test_q008_n1_script_signin_start(self):  # D-074, SPIKE-001 trace
        s = service_page()
        assert go(s, AUTH, NavType.LINK, user=False).decision.kind is ALLOW
        assert go(s, AUTH, NavType.OTHER, user=False).decision.kind is ALLOW

    def test_n1_not_for_consent_or_third_party(self):
        s = service_page()
        assert go(s, AUTH + "&prompt=consent").decision.kind is BLOCK
        assert go(s, AUTH_3P).decision.kind is BLOCK

    def test_n1_needs_own_committed_host(self):
        s = new_page_state(PageKind.SERVICE, ServiceId.TEAMS)  # nothing committed yet
        assert go(s, AUTH).decision.kind is BLOCK
        s = commit(new_page_state(PageKind.SERVICE, ServiceId.TEAMS), "https://outlook.office.com/mail/")
        assert go(s, AUTH).decision.kind is BLOCK

    def test_n1_only_authorize_path(self):
        s = service_page()
        assert go(s, "https://login.microsoftonline.com/common/login").decision.kind is BLOCK

    def test_user_click_to_signin_is_blocked_in_app(self):  # D-045 B2, D-092: never the browser
        s = service_page()
        assert go(s, AUTH, user=True).decision.kind is BLOCK

    def test_silent_sign_in_brokered_by_the_page_own_service(self):
        s = service_page()
        assert go(s, brokered()).decision.kind is ALLOW  # Teams' own script, silent, answered at Teams' address
        assert go(s, brokered(prompt=None)).decision.kind is BLOCK  # an interactive embedded-app sign-in stays out
        assert go(s, brokered(broker=OUTLOOK_FP, back="https://outlook.office.com/mail/")).decision.kind is BLOCK


class TestOrgPageSignIn:
    """SharePoint renews its sign-in from its own page: a tab showing the organisation's SharePoint (or a document
    on it in Word) stayed white because every such step was blocked (owner 2026-12-15)."""

    SP = "00000003-0000-0ff1-ce00-000000000000"

    def login(self, back="https://contoso.sharepoint.com/_forms/default.aspx", cid=SP):
        return (f"https://login.microsoftonline.com/common/oauth2/authorize?client_id={cid}&response_mode=form_post"
                f"&response_type=code%20id_token&scope=openid&nonce=1&redirect_uri={quote(back, safe='')}")  # fmt: skip

    def test_sharepoint_and_a_document_page_may_renew_their_sign_in(self):
        sp = service_page(ServiceId.SHAREPOINT, "https://contoso.sharepoint.com/sites/Sales/")
        word = service_page(ServiceId.WORD, DOC)  # a document on the organisation's OneDrive, in Word
        for st, back in ((sp, "https://contoso.sharepoint.com/_forms/default.aspx"),
                         (word, "https://contoso-my.sharepoint.com/_forms/default.aspx")):  # fmt: skip
            for typ in (NavType.OTHER, NavType.REDIRECT, NavType.FORM):
                r = go(st, self.login(back), typ)
                assert r.decision.kind is ALLOW and r.state.chain_signin_allowed

    def test_a_document_in_word_comes_back_from_the_sign_in(self):
        back = "https://contoso-my.sharepoint.com/_forms/default.aspx"
        st = service_page(ServiceId.WORD, DOC)
        r = go(st, self.login(back), NavType.OTHER)
        st = commit(r.state, self.login(back))
        r = go(st, back, NavType.FORM)
        assert r.decision.kind is ALLOW
        st = commit(r.state, back)
        assert go(st, DOC, NavType.REDIRECT).decision.kind is ALLOW
        # Not with the setting off, and a script on Word's own start page still can't move it to the organisation.
        assert go(commit(go(service_page(ServiceId.WORD, DOC), self.login(back), NavType.OTHER).state,
                         self.login(back)), back, NavType.FORM, ctx=BRW).decision.kind is BLOCK  # fmt: skip
        start = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        assert go(start, back, NavType.OTHER).decision.kind is BLOCK

    def test_only_sharepoints_own_sign_in_back_to_the_organisation(self):
        sp = service_page(ServiceId.SHAREPOINT, "https://contoso.sharepoint.com/sites/Sales/")
        assert go(sp, self.login("https://evil.example/cb"), NavType.OTHER).decision.kind is BLOCK
        assert go(sp, self.login(cid=FP), NavType.OTHER).decision.kind is BLOCK  # Teams' client id
        assert go(sp, self.login(), NavType.OTHER, ctx=NavContext(None, True, now=0.0)).decision.kind is BLOCK
        assert go(sp, self.login(), user=True).decision.kind is not ALLOW  # a clicked link is no renewal
        other = service_page(ServiceId.SHAREPOINT, "https://fabrikam.sharepoint.com/")  # not our organisation
        assert go(other, self.login(), NavType.OTHER).decision.kind is BLOCK


class TestConsent:
    def test_click_then_redirect_unknown_client(self):
        s = service_page()
        r = go(s, "https://teams.microsoft.com/l/app/x", user=True)
        assert r.decision.kind is ALLOW
        assert go(r.state, AUTH_3P, NavType.REDIRECT).decision.kind is BLOCK  # D-092

    def test_first_party_prompt_consent(self):
        s = service_page()
        r = go(s, "https://teams.microsoft.com/l/app/x", user=True)
        assert go(r.state, AUTH + "&prompt=consent", NavType.REDIRECT).decision.kind is BROWSER

    def test_automatic_form_to_third_party(self):
        assert go(service_page(), AUTH_3P, NavType.FORM).decision.kind is BLOCK

    def test_encoded_adminconsent(self):
        u = "https://login.microsoftonline.com/common/%61dminconsent?client_id=x"
        assert go(service_page(), u, user=True).decision.kind is BROWSER
        assert go(service_page(), u).decision.kind is BLOCK

    def test_consent_even_in_signin_session(self):
        s = replace(service_page(), signin_session=True)
        assert go(s, AUTH + "&prompt=admin_consent", NavType.FORM, True).decision.kind is BROWSER


class TestClicks:
    def test_chat_link(self):
        r = go(service_page(), EXAMPLE, user=True)
        assert r.decision.kind is BROWSER and r.decision.url == EXAMPLE
        assert r.audit[0].etype is AuditType.LINK_TO_BROWSER and r.audit[0].host == "example.com"

    def test_safe_links_redirect_chain(self):
        r = go(service_page(), "https://teams.microsoft.com/l/link?url=x", user=True)
        r = go(r.state, "https://nam02.safelinks.protection.outlook.com/?url=x", NavType.REDIRECT)
        assert r.decision.kind is BROWSER

    def test_click_then_script_navigation(self):
        r = go(service_page(), "https://teams.microsoft.com/x", user=True)
        assert go(r.state, EXAMPLE, NavType.LINK, user=False).decision.kind is BLOCK

    def test_automatic_external(self):
        r = go(service_page(), EXAMPLE)
        assert r.decision.kind is BLOCK and r.audit[0].etype is AuditType.NAV_BLOCKED

    def test_typed_without_token_is_not_a_click(self):
        assert go(service_page(), EXAMPLE, NavType.TYPED, user=True).decision.kind is BLOCK

    def test_http_scheme(self):
        assert go(service_page(), "http://outlook.office.com/", user=True).decision.kind is BROWSER
        assert go(service_page(), "http://outlook.office.com/").decision.kind is BLOCK

    def test_mailto(self):
        r = go(service_page(), "mailto:a@b.com?subject=Hi", user=True)
        assert r.decision.kind is COMPOSE and r.decision.mail.subject == "Hi"
        assert go(service_page(), "mailto:a@b.com").decision.kind is BLOCK
        assert go(service_page(), "mailto:bad", user=True).decision.kind is BLOCK

    @pytest.mark.parametrize("url", ["file:///etc/passwd", "smb://host/share", "ms-word:ofe|u|x", "javascript:x",
                                     "data:text/html,x", "about:srcdoc", "wss://example.com/"])  # fmt: skip
    def test_other_schemes_blocked(self, url):
        assert go(service_page(), url, user=True).decision.kind is BLOCK

    def test_other_service(self):
        assert go(service_page(), "https://outlook.office.com/mail/").decision.kind is BLOCK
        r = go(service_page(), "https://outlook.office.com/mail/", user=True)
        assert r.decision.kind is IN_SERVICE and r.decision.target_service is ServiceId.OUTLOOK

    def test_own_host(self):
        assert go(service_page(), "https://teams.microsoft.com/other").decision.kind is ALLOW

    def test_device_login(self):
        s = mark_app_start(
            service_page(), parse_url("https://login.microsoftonline.com/common/oauth2/deviceauth"), now=0.0
        )
        u = "https://login.microsoftonline.com/common/oauth2/deviceauth"
        assert go(s, u, NavType.TYPED, True).decision.kind is BLOCK
        assert go(service_page(), u, user=True).decision.kind is BROWSER

    def test_lookalike(self):
        assert go(service_page(), "https://teams.microsoft.com.evil.com/", user=True).decision.kind is BROWSER
        assert go(service_page(), "https://teams.microsoft.com.evil.com/").decision.kind is BLOCK

    def test_live_login_top_level_blocked(self):  # D-075
        assert go(service_page(), "https://login.live.com/Me.htm").decision.kind is BLOCK


class TestDocuments:
    def test_app_setting(self):
        r = go(service_page(), DOC, user=True)
        assert r.decision.kind is IN_SERVICE and r.decision.target_service is ServiceId.WORD

    def test_browser_setting(self):
        assert go(service_page(), DOC, user=True, ctx=BRW).decision.kind is BROWSER

    def test_browser_setting_inside_sharepoint(self):
        sp = service_page(ServiceId.SHAREPOINT, "https://contoso.sharepoint.com/")
        assert go(sp, DOC, user=True, ctx=BRW).decision.kind is BROWSER

    def test_foreign_tenant(self):
        assert go(service_page(), "https://evil.sharepoint.com/a.docx", user=True).decision.kind is BROWSER

    def test_port(self):
        assert go(service_page(), "https://contoso.sharepoint.com:8443/a.docx", user=True).decision.kind is BROWSER

    def test_script_opened_document(self):
        sp = service_page(ServiceId.ONEDRIVE, "https://contoso-my.sharepoint.com/")
        assert go(sp, DOC, ctx=BRW).decision.kind is BLOCK
        assert go(sp, DOC, ctx=APP).decision.kind is ALLOW  # own host, M10b → M11

    def test_handoff_arrival_allowed(self):  # M10 arrival
        word = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        s = mark_handoff(word, parse_url(DOC), now=100.0)
        r = go(s, DOC, NavType.TYPED, True, ctx=replace(APP, now=101.0))
        assert r.decision.kind is ALLOW and r.state.handoff_arrival

    def test_d068_b2_word_click_respects_browser_setting(self):
        word = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        assert go(word, DOC, user=True, ctx=BRW).decision.kind is BROWSER
        assert go(word, DOC, user=True, ctx=APP).decision.kind is ALLOW


class TestTokens:
    def test_app_start_wrong_url_first(self):
        s = mark_app_start(new_page_state(PageKind.SERVICE, ServiceId.TEAMS), parse_url(TEAMS), now=0.0)
        r = go(s, "https://teams.microsoft.com/other", NavType.LINK, False)
        assert not r.state.chain_app_started and r.state.pending_app_url is None
        r2 = go(r.state, TEAMS, NavType.TYPED, True)
        assert not r2.state.chain_app_started

    def test_app_start_is_never_a_click(self):  # D-068 B3
        s = mark_app_start(service_page(), parse_url(EXAMPLE), now=0.0)
        r = go(s, EXAMPLE, NavType.TYPED, True)
        assert not r.state.chain_click and r.decision.kind is BLOCK

    def test_handoff_mismatch(self):
        word = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        s = mark_handoff(word, parse_url(DOC), now=0.0)
        r = go(s, "https://contoso-my.sharepoint.com/other.docx", NavType.TYPED, True, ctx=BRW)
        assert not r.state.chain_click and r.decision.kind is BLOCK

    def test_handoff_never_grants_app_start(self):
        s = mark_handoff(service_page(), parse_url(AUTH), now=0.0)
        r = go(s, AUTH, NavType.TYPED, True)
        assert not r.state.chain_app_started and r.decision.kind is BLOCK  # D-092

    def test_token_expires(self):  # D-068 B3
        word = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        s = mark_handoff(word, parse_url(DOC), now=0.0)
        r = go(s, DOC, NavType.TYPED, True, ctx=replace(BRW, now=TOKEN_TTL_S + 0.1))
        assert not r.state.chain_click and r.decision.kind is BLOCK

    def test_token_cleared_on_commit(self):
        s = mark_app_start(service_page(), parse_url(TEAMS), now=0.0)
        assert commit(s, TEAMS).pending_app_url is None


class TestSubframes:
    def sub(self, s, url, user=False, ctx=APP):
        return go(s, url, NavType.LINK, user, FrameKind.SUB, ctx)

    def test_click_external(self):
        assert self.sub(service_page(), EXAMPLE, True).decision.kind is ALLOW  # stays in its frame (D-095)

    def test_click_http(self):
        assert self.sub(service_page(), "http://example.com/", True).decision.kind is BLOCK  # D-095

    def test_click_mailto(self):
        assert self.sub(service_page(), "mailto:a@b.com", True).decision.kind is COMPOSE

    def test_click_own_doc(self):
        assert self.sub(service_page(), DOC, True).decision.kind is IN_SERVICE
        assert self.sub(service_page(), DOC, True, ctx=BRW).decision.kind is BROWSER

    def test_click_allowed_host(self):
        assert self.sub(service_page(), "https://statics.teams.cdn.office.net/x", True).decision.kind is ALLOW

    def test_automatic_third_party(self):
        assert self.sub(service_page(), "https://app.contoso-partner.com/tab").decision.kind is ALLOW

    def test_automatic_data_blob_http(self):
        for u in ("data:text/html,x", "blob:https://teams.microsoft.com/x", "http://x.com/"):
            assert self.sub(service_page(), u).decision.kind is BLOCK

    def test_about_blank(self):
        assert self.sub(service_page(), "about:blank").decision.kind is ALLOW

    def test_silent_sso_frame(self):  # SPIKE-001: hidden authorize iframe
        assert self.sub(service_page(), AUTH).decision.kind is ALLOW
        assert self.sub(service_page(), AUTH_3P).decision.kind is BLOCK
        assert self.sub(service_page(), AUTH + "&prompt=consent").decision.kind is BLOCK

    def test_excel_document_frames_load(self):
        """A workbook of the organisation in Excel (trace 2026-12-19): the Microsoft 365 shell's hidden token frame
        and the add-in frame (a 10 KB address) were blocked, and Excel retried every ~11 s before showing data."""
        excel = service_page(ServiceId.EXCEL, "https://excel.cloud.microsoft/")
        shell = AUTH.replace(FP, "89bee1f7-5e6e-4d8a-9f3d-ecd601259da7").replace("/common/", "/organizations/")
        assert self.sub(excel, shell + "&prompt=none").decision.kind is ALLOW
        assert self.sub(excel, shell + "&prompt=consent").decision.kind is BLOCK
        addins = "https://contoso.sharepoint.com/_layouts/15/OfficeExtensionManager.aspx?" + "a" * 10400
        assert self.sub(excel, addins).decision.kind is ALLOW
        assert self.sub(excel, addins + "a" * 40000).decision.kind is BLOCK  # still a bound

    def test_silent_renewal_brokered_for_an_embedded_app(self):
        """Teams renews its embedded apps' tokens in a hidden frame, for their own client ids, brokered by Teams.
        Blocked, Teams stalled after a day without the app until a reload or a new sign-in (2026-12-09)."""
        assert self.sub(service_page(), brokered()).decision.kind is ALLOW
        for url in (brokered(prompt=None), brokered(prompt="login"), brokered(prompt="consent"),
                    brokered(broker="11111111-2222-3333-4444-555555555555"), brokered(back="https://example.com/v2"),
                    brokered(back="http://teams.microsoft.com/v2"), brokered() + f"&brk_client_id={FP}",
                    brokered(redirect="https://example.com/cb")):  # the code must go back to the broker  # fmt: skip
            assert self.sub(service_page(), url).decision.kind is BLOCK, url

    def test_live_probe_frame_allowed(self):  # D-075
        assert self.sub(service_page(), "https://login.live.com/Me.htm").decision.kind is ALLOW

    def test_subframe_click_does_not_change_main_chain(self):
        s = service_page()
        r = self.sub(s, EXAMPLE, True)
        assert r.state == s
        assert go(r.state, EXAMPLE, NavType.REDIRECT).decision.kind is BLOCK


class TestUtility:
    def org_page(self):
        return new_page_state(PageKind.UTILITY, None, purpose=UtilityPurpose.ORG_LOOKUP)

    # ADR-0018: the hidden page that fetches a file of the organisation for the right-click Download.
    OWN = NavContext(OrgHosts("teamsite.contoso.com", "mydocs.contoso.com"), office_in_app=False, now=0.0)
    FILE = "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF?download=1"
    SP_AUTH = ("https://login.microsoftonline.com/0a1b2c3d-1111-2222-3333-444455556666/oauth2/authorize?client_id="
               "00000003-0000-0ff1-ce00-000000000000&response_mode=form_post"
               "&redirect_uri=https%3A%2F%2Fteamsite.contoso.com%2F_forms%2Fdefault.aspx")  # fmt: skip

    def download_page(self, ctx=OWN):
        page = new_page_state(PageKind.UTILITY, None, purpose=UtilityPurpose.DOWNLOAD)
        return go(mark_app_start(page, parse_url(self.FILE), now=0.0), self.FILE, NavType.TYPED, True, ctx=ctx)

    def test_download_helper_fetches_own_file(self):
        r = self.download_page()
        assert r.decision.kind is ALLOW
        r = go(r.state, self.SP_AUTH, NavType.REDIRECT, ctx=self.OWN)
        assert r.decision.kind is ALLOW
        r = go(commit(r.state, self.SP_AUTH), "https://teamsite.contoso.com/_forms/default.aspx", NavType.FORM, ctx=self.OWN)
        assert r.decision.kind is ALLOW
        assert go(r.state, self.FILE, NavType.REDIRECT, ctx=self.OWN).decision.kind is ALLOW

    def test_download_helper_stays_home(self):
        s = self.download_page().state
        elsewhere = self.SP_AUTH.replace("teamsite.contoso.com", "evil.example")
        teams_app = self.SP_AUTH.replace("00000003-0000-0ff1-ce00-000000000000", FP)
        for url in ("https://evil.example/x", elsewhere, teams_app, "http://teamsite.contoso.com/x"):
            assert go(s, url, NavType.REDIRECT, ctx=self.OWN).decision.kind is BLOCK, url
        assert self.download_page(NavContext(None, False, now=0.0)).decision.kind is BLOCK

    def test_org_lookup(self):
        s = mark_app_start(self.org_page(), parse_url(cat.ORG_LOOKUP_URL), now=0.0)
        r = go(s, cat.ORG_LOOKUP_URL, NavType.TYPED, True)
        assert r.decision.kind is ALLOW
        r = go(r.state, AUTH, NavType.REDIRECT)
        assert r.decision.kind is ALLOW
        r = go(r.state, "https://contoso-my.sharepoint.com/personal/x", NavType.REDIRECT)
        assert r.decision.kind is BLOCK and r.org_candidate.host == "contoso-my.sharepoint.com"

    def lookup(self, url=cat.ORG_LOOKUP_URL):
        s = mark_app_start(self.org_page(), parse_url(url), now=0.0)
        r = go(s, url, NavType.TYPED, True)
        assert r.decision.kind is ALLOW
        return r.state

    # Microsoft's launcher signs in with form_post back to itself, then moves on [Verified 2026-12-14].
    LAUNCH_AUTH = ("https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id="
                   "4765445b-32c6-49b0-83e6-1d93765276ca&redirect_uri=https%3A%2F%2Fwww.office.com%2Flandingv2"
                   "&response_mode=form_post&scope=openid")  # fmt: skip

    def signed_in_at_launcher(self, url=cat.ORG_LOOKUP_URL):
        r = go(self.lookup(url), self.LAUNCH_AUTH, NavType.REDIRECT)
        assert r.decision.kind is ALLOW
        s = commit(r.state, self.LAUNCH_AUTH)
        r = go(s, "https://www.office.com/landingv2", NavType.FORM)
        assert r.decision.kind is ALLOW
        return commit(r.state, "https://www.office.com/landingv2")

    def test_launcher_form_post_sign_in(self):
        r = go(self.signed_in_at_launcher(), "https://contoso-my.sharepoint.com/personal/x", NavType.OTHER)
        assert r.decision.kind is BLOCK and r.org_candidate.host == "contoso-my.sharepoint.com"

    def test_own_address_straight_from_the_launcher(self):
        s = self.signed_in_at_launcher(cat.ORG_SITE_LOOKUP_URL)
        r = go(s, "https://sites.contoso.com/_layouts/15/sharepoint.aspx", NavType.REDIRECT)
        assert r.decision.kind is BLOCK and r.org_candidate.host == "sites.contoso.com"

    def test_own_address_never_from_the_sign_in(self):  # federated sign-in pages are not the organisation's files
        r = go(self.lookup(), self.LAUNCH_AUTH, NavType.REDIRECT)
        r = go(commit(r.state, self.LAUNCH_AUTH), "https://sts.contoso.com/adfs/ls/", NavType.REDIRECT)
        assert r.decision.kind is BLOCK and r.org_candidate is None

    def test_launcher_chain_needs_the_app_start(self):
        s = commit(self.org_page(), "https://evil.example/")
        assert go(s, "https://www.office.com/landingv2", NavType.FORM).decision.kind is BLOCK
        r = go(self.lookup(), "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id="
               "4765445b-32c6-49b0-83e6-1d93765276ca&redirect_uri=https%3A%2F%2Fevil.example%2F", NavType.REDIRECT)
        assert r.decision.kind is BLOCK  # the sign-in may only return to the launcher

    def test_no_candidate_without_app_start(self):
        r = go(self.org_page(), "https://contoso-my.sharepoint.com/", NavType.REDIRECT)
        assert r.decision.kind is BLOCK and r.org_candidate is None

    def test_no_candidate_for_lookalike(self):
        # Never derived as a SharePoint tenant (MOD-TENANT); and only the launcher can name an organisation's own
        # address, which MOD-ORG then needs twice (OneDrive, SharePoint) and the user confirms.
        r = go(self.lookup(), self.LAUNCH_AUTH, NavType.REDIRECT)
        r = go(commit(r.state, self.LAUNCH_AUTH), "https://evil-my.sharepoint.com.attacker.com/", NavType.REDIRECT)
        assert r.decision.kind is BLOCK and r.org_candidate is None

    def test_clicks_never_apply(self):
        assert go(self.org_page(), EXAMPLE, user=True).decision.kind is BLOCK

    def test_sign_out(self):
        s = new_page_state(PageKind.UTILITY, None, purpose=UtilityPurpose.SIGN_OUT)
        s = mark_app_start(s, parse_url(cat.sign_out_url()), now=0.0)
        r = go(s, cat.sign_out_url(), NavType.TYPED, True)
        assert r.decision.kind is ALLOW
        assert go(r.state, EXAMPLE, NavType.REDIRECT).decision.kind is BLOCK

    def test_utility_commit_has_no_observation(self):
        assert observe_commit(self.org_page(), CommitEvent(AUTH, FrameKind.MAIN))[1] is None


class TestPopups:
    def popup(self):
        r = decide_new_window(NewWindowEvent("", True), service_page(), APP)
        assert r.kind is WindowDecisionKind.OPEN_POPUP
        return r.popup_state

    def test_signin_popup_flow(self):
        p = self.popup()
        assert go(p, "about:blank").decision.kind is ALLOW
        r = go(p, AUTH, NavType.OTHER)
        assert r.decision.kind is ALLOW
        p = commit(r.state, AUTH)
        assert p.popup_phase is PopupPhase.SIGNIN_COMMITTED and should_show_popup(p)
        assert go(p, "https://teams.microsoft.com/v2/auth", NavType.REDIRECT).decision.kind is ALLOW

    def test_popup_click_external(self):
        assert go(self.popup(), EXAMPLE, user=True).decision.kind is BROWSER

    def test_popup_automatic_other_service(self):
        assert go(self.popup(), "https://outlook.office.com/").decision.kind is BLOCK

    def test_popup_never_in_service(self):
        assert go(self.popup(), "https://outlook.office.com/", user=True).decision.kind is BROWSER

    def test_about_blank_after_commit_blocked(self):
        p = commit(go(self.popup(), AUTH).state, AUTH)
        assert go(p, "about:blank").decision.kind is BLOCK

    def test_timeout(self):
        p = self.popup()
        assert popup_timeout(p, 4.9) == (False, ())
        close, audit = popup_timeout(p, 5.0)
        assert close and audit[0].etype is AuditType.POPUP_CLOSED
        p2 = replace(p, popup_phase=PopupPhase.SIGNIN_COMMITTED)
        assert popup_timeout(p2, 100)[0] is False
        assert not should_show_popup(p)
        with pytest.raises(ValueError):
            popup_timeout(service_page(), 1)
        with pytest.raises(ValueError):
            should_show_popup(service_page())


class TestNewWindow:
    def nw(self, url, user=True, opener=None, ctx=APP):
        return decide_new_window(NewWindowEvent(url, user), opener or service_page(), ctx).kind

    def test_cases(self):
        assert self.nw("about:blank", user=False) is WindowDecisionKind.BLOCK
        assert self.nw("about:blank") is WindowDecisionKind.OPEN_POPUP
        assert self.nw(AUTH + "&prompt=consent") is WindowDecisionKind.OPEN_IN_BROWSER
        assert self.nw(AUTH) is WindowDecisionKind.OPEN_POPUP
        assert self.nw(AUTH_3P) is WindowDecisionKind.BLOCK  # D-092: sign-in hosts never go to the browser
        assert self.nw("mailto:a@b.com") is WindowDecisionKind.COMPOSE_MAIL
        assert self.nw("mailto:x") is WindowDecisionKind.BLOCK
        assert self.nw(EXAMPLE) is WindowDecisionKind.OPEN_IN_BROWSER
        assert self.nw("http://example.com/") is WindowDecisionKind.OPEN_IN_BROWSER
        assert self.nw(DOC) is WindowDecisionKind.OPEN_IN_SERVICE
        assert self.nw(DOC, ctx=BRW) is WindowDecisionKind.OPEN_IN_BROWSER
        assert self.nw("https://outlook.office.com/") is WindowDecisionKind.OPEN_IN_SERVICE
        assert (
            self.nw("https://teams.microsoft.com/x") is WindowDecisionKind.OPEN_POPUP
        )  # own-app pop-out stays in app (D-098)
        assert self.nw("file:///x") is WindowDecisionKind.BLOCK
        assert self.nw("garbage") is WindowDecisionKind.BLOCK

    def test_clicked_chat_link_via_long_teams_safe_links_page_goes_to_browser(self):
        safe = ("https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html"
                "?url=https%3A%2F%2Fexample.com%2F&pc=" + "a" * 3000)  # fmt: skip
        r = decide_new_window(NewWindowEvent(safe, True), service_page(), APP)
        assert r.kind is WindowDecisionKind.OPEN_IN_BROWSER and r.url == safe

    def test_teams_safe_links_page_around_an_own_document_goes_to_the_browser(self):
        # Teams' "Open in browser" (and a chat link to a file) is wrapped like this: the owner wants it in the browser
        # (2026-12-22); "Open in Desktop App" is the way into the app.
        doc = "https://contoso.sharepoint.com/:x:/g/personal/u/EaBc?e=1"
        safe = ("https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html?url="
                + quote(doc, safe="") + "&locale=en-us&pc=" + "a" * 3000)  # fmt: skip
        # In every case: the browser, through Microsoft's link check.
        cases = ((safe, APP), (safe, BRW), (safe, NavContext(None, True, now=0.0)), (safe.replace("contoso", "fabrikam"), APP))
        for url, ctx in cases:
            r = decide_new_window(NewWindowEvent(url, True), service_page(), ctx)
            assert r.kind is WindowDecisionKind.OPEN_IN_BROWSER and r.url == url

    def test_own_document_from_its_own_app_opens_in_its_tab(self):
        # PowerPoint's start page opens a file in a new window: a pop-out could never load the organisation's
        # address, so the file opens in the PowerPoint tab, like a clicked link to it from elsewhere.
        pp = service_page(ServiceId.POWERPOINT, "https://powerpoint.cloud.microsoft/")
        deck = "https://contoso-my.sharepoint.com/:p:/g/personal/u/EaBc"
        r = decide_new_window(NewWindowEvent(deck, True), pp, APP)
        assert r.kind is WindowDecisionKind.OPEN_IN_SERVICE and r.target_service is ServiceId.POWERPOINT
        assert r.url == deck
        assert decide_new_window(NewWindowEvent(deck, True), pp, BRW).kind is WindowDecisionKind.OPEN_IN_BROWSER

    def test_own_document_loaded_into_a_blank_pop_out_opens_in_its_tab(self):
        pp = service_page(ServiceId.POWERPOINT, "https://powerpoint.cloud.microsoft/")
        p = decide_new_window(NewWindowEvent("", True), pp, APP).popup_state
        deck = "https://contoso-my.sharepoint.com/personal/u/Documents/deck.pptx"
        r = go(p, deck, NavType.OTHER)
        assert r.decision.kind is IN_SERVICE and r.decision.target_service is ServiceId.POWERPOINT
        assert go(p, deck, NavType.OTHER, ctx=BRW).decision.kind is BLOCK
        # Only a document of the pop-out's own app: a Teams pop-out still never moves a tab by script.
        assert go(TestPopups().popup(), DOC, NavType.OTHER).decision.kind is BLOCK

    def test_opener_popup(self):
        p = decide_new_window(NewWindowEvent("", True), service_page(), APP).popup_state
        assert self.nw("about:blank", opener=p) is WindowDecisionKind.BLOCK


class TestFailClosed:
    def test_invalid_url(self):
        r = go(service_page(), "https://exa mple.com/", user=True)
        assert r.decision.kind is BLOCK and r.audit[0].etype is AuditType.NAV_BLOCKED

    def test_garbage_state(self):
        r = decide_navigation(ev(EXAMPLE), None, APP)  # type: ignore[arg-type]
        assert r.decision.kind is BLOCK

    def test_blank_check(self):
        b = new_page_state(PageKind.BLANK_CHECK, None)
        assert go(b, "about:blank").decision.kind is ALLOW
        assert go(b, TEAMS, user=True).decision.kind is BLOCK


class TestObserveCommit:
    def test_subframe_ignored(self):
        s = service_page()
        assert observe_commit(s, CommitEvent(EXAMPLE, FrameKind.SUB)) == (s, None)

    def test_resets_chain(self):  # D-061 N-4
        r = go(service_page(), "https://teams.microsoft.com/x", user=True)
        s = commit(r.state, "https://teams.microsoft.com/x")
        assert not s.chain_click and s.last_main_nav_type is None
        assert go(s, EXAMPLE, NavType.REDIRECT).decision.kind is BLOCK

    def test_observation(self):
        s = mark_app_start(new_page_state(PageKind.SERVICE, ServiceId.TEAMS), parse_url(TEAMS), now=0.0)
        s = go(s, TEAMS, NavType.TYPED, True).state
        _, obs = observe_commit(s, CommitEvent(TEAMS, FrameKind.MAIN))
        assert obs.service is ServiceId.TEAMS and obs.app_started and not obs.on_signin_path

    def test_invalid_url(self):
        s = service_page()
        assert observe_commit(s, CommitEvent("bad url", FrameKind.MAIN)) == (s, None)


# ---------------------------------------------------------------- invariant fuzz
HOSTS = ["teams.microsoft.com", "outlook.office.com", "word.cloud.microsoft", "contoso.sharepoint.com",
         "contoso-my.sharepoint.com", "login.microsoftonline.com", "example.com", "evil.sharepoint.com",
         "login.live.com", "teams.microsoft.com.evil.com", "x.cdn.office.net", "forms.office.com",
         "evil-my.sharepoint.com"]  # fmt: skip
PATHS = ["/", "/common/oauth2/v2.0/authorize", "/common/login", "/a.docx", "/:w:/r/x", "/common/adminconsent",
         "/v2/", "/common/oauth2/deviceauth"]  # fmt: skip
QUERIES = ["", f"client_id={FP}", "client_id=evil", f"client_id={FP}&prompt=consent", "x=1"]
ALLOWED_TOP = {"teams.microsoft.com", "teams.cloud.microsoft", "outlook.office.com", "outlook.cloud.microsoft",
               "outlook.office365.com", "word.cloud.microsoft", "excel.cloud.microsoft",
               "powerpoint.cloud.microsoft", "contoso.sharepoint.com", "contoso-my.sharepoint.com",
               "login.microsoftonline.com", "login.microsoft.com", "www.office.com",
               "login.live.com", "teams.live.com", "outlook.live.com"}  # D-092 personal accounts  # fmt: skip


def test_fuzz_never_allows_foreign_top_level():
    rng = random.Random(1234)
    kinds = [PageKind.SERVICE, PageKind.POPUP, PageKind.UTILITY]
    for _ in range(3000):
        k = rng.choice(kinds)
        if k is PageKind.SERVICE:
            s = new_page_state(k, rng.choice(list(ServiceId)))
        elif k is PageKind.POPUP:
            s = new_page_state(k, None, rng.choice(list(ServiceId)))
        else:
            s = new_page_state(k, None, purpose=rng.choice(list(UtilityPurpose)))
        ctx = rng.choice([APP, BRW, NavContext(None, True, now=0.0)])
        for _step in range(rng.randint(1, 8)):
            url = f"https://{rng.choice(HOSTS)}{rng.choice(PATHS)}"
            q = rng.choice(QUERIES)
            url = url + ("?" + q if q else "")
            if rng.random() < 0.2:
                s = (
                    mark_app_start(s, parse_url(url), now=0.0)
                    if rng.random() < 0.5
                    else mark_handoff(s, parse_url(url), now=0.0)
                )
            e = ev(url, rng.choice(list(NavType)), rng.random() < 0.5)
            r = decide_navigation(e, s, ctx)
            if r.decision.kind is ALLOW:
                u = parse_url(url)
                # Foreign top-level pages only inside a sign-in started on Microsoft's host (federation /
                # MFA set-up, D-100), and never by a plain link click unless it is a Microsoft helper page.
                federated = s.signin_session and (e.nav_type in (NavType.REDIRECT, NavType.FORM, NavType.OTHER)
                                                  or cat.is_signin_helper(u))  # fmt: skip
                assert u.host in ALLOWED_TOP or federated, (url, s)
                assert not cat.is_consent_request(u), (url, s)
                assert not cat.is_browser_only(u), (url, s)
                if cat.is_sign_in_host(u):
                    assert cat.is_first_party_signin(u), (url, s)
            s = r.state
            if rng.random() < 0.4:
                s = observe_commit(s, CommitEvent(url, FrameKind.MAIN))[0] if r.decision.kind is ALLOW else s


def test_utility_only_loads_its_fixed_address():  # fuzz finding
    for purpose in UtilityPurpose:
        s = new_page_state(PageKind.UTILITY, None, purpose=purpose)
        s = mark_app_start(s, parse_url(EXAMPLE), now=0.0)
        assert go(s, EXAMPLE, NavType.TYPED, True).decision.kind is BLOCK


class TestAdsAndFrameClicks:
    """Round-2 trace 2026-11-28 (D-095): Outlook.com ad frames opened the browser on every click."""

    def test_ad_frames_never_load(self):
        for url in ("https://adsdkprod.azureedge.net/assets/sf/v1.0.1/safeframe-v2.html",
                    "https://acdn.adnxs.com/dmp/async_usersync.html"):  # fmt: skip
            for user in (False, True):
                r = decide_navigation(ev(url, NavType.OTHER, user, frame=FrameKind.SUB), service_page(), APP)
                assert r.decision.kind is BLOCK

    def test_word_web_client_is_allowed(self):
        word = service_page(ServiceId.WORD, "https://word.cloud.microsoft/")
        auth = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id=2821b473-fe24-4c86-ba16-62834d6e80c3"
        assert go(word, auth, NavType.LINK).decision.kind is ALLOW


def test_outlook_pop_out_opens_in_app_and_shows_on_its_own_page():
    """teams-for-linux #3203: Outlook pop-outs left the app (D-098)."""
    from m365linux.domain.nav import decide_new_window, should_show_popup
    from m365linux.domain.types import NewWindowEvent, WindowDecisionKind

    outlook = service_page(ServiceId.OUTLOOK, "https://outlook.live.com/mail/")
    r = decide_new_window(NewWindowEvent("https://outlook.live.com/mail/deeplink/compose", True), outlook, APP)
    assert r.kind is WindowDecisionKind.OPEN_POPUP
    popup, _ = observe_commit(
        r.popup_state, CommitEvent("https://outlook.live.com/mail/deeplink/compose", FrameKind.MAIN)
    )
    assert should_show_popup(popup)
    # A script (no click) still can't open windows, and foreign sites still go to the browser.
    assert (
        decide_new_window(NewWindowEvent("https://outlook.live.com/x", False), outlook, APP).kind
        is WindowDecisionKind.BLOCK
    )
    assert decide_new_window(NewWindowEvent(EXAMPLE, True), outlook, APP).kind is WindowDecisionKind.OPEN_IN_BROWSER


def test_ad_windows_and_main_frame_ads_never_reach_the_browser():
    """Owner report 2026-11-28: acdn.adnxs.com/dmp/async_usersync.html opened in the system browser (D-100)."""
    from m365linux.domain.nav import decide_new_window
    from m365linux.domain.types import NewWindowEvent, WindowDecisionKind

    ad = "https://acdn.adnxs.com/dmp/async_usersync.html?seller_id=280"
    outlook = service_page(ServiceId.OUTLOOK, "https://outlook.live.com/mail/")
    assert decide_new_window(NewWindowEvent(ad, True), outlook, APP).kind is WindowDecisionKind.BLOCK
    assert go(outlook, ad, NavType.LINK, True).decision.kind is BLOCK
