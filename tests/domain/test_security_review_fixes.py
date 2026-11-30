"""Security review 2026-11-07, items 1–3: chain reset, restricted sign-in paths, own-hop redirect."""

from dataclasses import replace

from m365linux.domain import catalogue as cat
from m365linux.domain.nav import mark_handoff, new_page_state
from m365linux.domain.types import FrameKind, NavDecisionKind, NavType, PageKind, PopupPhase, ServiceId
from m365linux.domain.url import parse_url

from .test_nav import (
    ALLOW,
    AUTH,
    AUTH_3P,
    BLOCK,
    BROWSER,
    DOC,
    EXAMPLE,
    TEAMS,
    commit,
    go,
    service_page,
)

LOGIN = "https://login.microsoftonline.com"
SIGN_OUT = NavDecisionKind.SIGN_OUT
AUTH_OFFICE = f"{LOGIN}/common/oauth2/v2.0/authorize?client_id=4765445b-32c6-49b0-83e6-1d93765276ca"
SAML = f"{LOGIN}/common/saml2?SAMLRequest=abc"
WSFED_EVIL = f"{LOGIN}/common/wsfed?wa=wsignin1.0&wreply=https://evil.example/collect"
LOGOUT_OK = f"{LOGIN}/common/oauth2/v2.0/logout?post_logout_redirect_uri=https://teams.microsoft.com/"
LOGOUT_EVIL = f"{LOGIN}/common/oauth2/v2.0/logout?post_logout_redirect_uri=https://evil.example/"


# ---------------------------------------------------------------- item 1: chain reset
class TestChainEndsOnNonAllow:
    def test_click_to_browser_then_script_redirect_is_blocked(self):
        st = service_page()
        r = go(st, EXAMPLE, user=True)
        assert r.decision.kind is BROWSER
        # The page did not move; a later script-driven "redirect" must not inherit the click.
        r2 = go(r.state, "https://evil.example/x", typ=NavType.REDIRECT)
        assert r2.decision.kind is BLOCK

    def test_blocked_navigation_clears_app_start(self):
        st = service_page()
        r = go(st, "file:///etc/passwd", user=True)
        assert r.decision.kind is BLOCK
        assert not r.state.chain_click and not r.state.chain_app_started and r.state.last_main_nav_type is None

    def test_allowed_chain_still_carries_click_through_real_redirects(self):
        st = service_page()
        r = go(st, "https://teams.microsoft.com/l/chat", user=True)
        assert r.decision.kind is ALLOW
        r2 = go(r.state, EXAMPLE, typ=NavType.REDIRECT)
        assert r2.decision.kind is BROWSER  # click carried by a real server redirect (FR-F7-32)


# ---------------------------------------------------------------- item 2: restricted sign-in paths
class TestRestrictedSigninPaths:
    def test_catalogue_helpers(self):
        assert cat.is_restricted_signin_path(parse_url(SAML))
        assert cat.is_restricted_signin_path(parse_url(LOGOUT_OK))
        assert not cat.is_restricted_signin_path(parse_url(AUTH))
        assert cat.return_targets_ok(parse_url(LOGOUT_OK))
        assert not cat.return_targets_ok(parse_url(LOGOUT_EVIL))
        assert not cat.return_targets_ok(parse_url(WSFED_EVIL))
        assert not cat.return_targets_ok(
            parse_url(f"{LOGIN}/common/oauth2/v2.0/logout?post_logout_redirect_uri=http://teams.microsoft.com/")
        )

    def test_service_redirect_to_saml_is_blocked(self):
        st = service_page()
        assert go(st, SAML, typ=NavType.REDIRECT).decision.kind is BLOCK

    def test_service_script_logout_runs_the_apps_sign_out(self):
        # Teams/Outlook "Sign out": the page never loads the logout, the app signs out and wipes (v1.0.1).
        st = service_page()
        for typ in (NavType.OTHER, NavType.REDIRECT, NavType.FORM):
            assert go(st, LOGOUT_OK, typ=typ).decision.kind is SIGN_OUT
        assert go(st, f"{LOGIN}/common/uxlogout", typ=NavType.OTHER).decision.kind is SIGN_OUT
        outlook = service_page(ServiceId.OUTLOOK, "https://outlook.office.com/mail/")
        assert go(outlook, LOGOUT_OK, typ=NavType.OTHER).decision.kind is SIGN_OUT

    def test_logout_link_never_signs_out(self):
        # A logout link posted in a chat: clicked, it goes to the browser; never a wipe from a message.
        st = service_page()
        assert go(st, LOGOUT_OK, user=True).decision.kind is BROWSER
        assert go(st, LOGOUT_OK).decision.kind is BLOCK

    def test_logout_link_opened_as_new_window_does_not_load_in_a_popup(self):
        popup = new_page_state(PageKind.POPUP, None, ServiceId.TEAMS)
        assert go(popup, LOGOUT_OK, typ=NavType.OTHER).decision.kind is not ALLOW
        assert go(popup, SAML).decision.kind is ALLOW  # sign-in steps in a popup still work

    def test_logout_only_from_the_service_itself(self):
        foreign = commit(new_page_state(PageKind.SERVICE, ServiceId.TEAMS), EXAMPLE)  # not on its own host
        assert go(foreign, LOGOUT_OK, typ=NavType.OTHER).decision.kind is not SIGN_OUT
        popup = new_page_state(PageKind.POPUP, None, ServiceId.TEAMS)
        assert go(popup, LOGOUT_OK, typ=NavType.OTHER).decision.kind is not SIGN_OUT
        assert go(service_page(), SAML, typ=NavType.OTHER).decision.kind is BLOCK  # not a logout

    def test_click_to_saml_goes_to_browser(self):
        assert go(service_page(), SAML, user=True).decision.kind is BROWSER

    def test_saml_inside_running_signin_session_is_allowed(self):
        st = service_page()
        st = go(st, AUTH, typ=NavType.REDIRECT).state  # own redirect, allowed
        st = commit(st, AUTH)  # session starts on commit
        assert st.signin_session
        assert go(st, SAML, typ=NavType.FORM).decision.kind is ALLOW

    def test_logout_with_foreign_return_blocked_even_in_session(self):
        st = commit(go(service_page(), AUTH, typ=NavType.REDIRECT).state, AUTH)
        assert go(st, LOGOUT_EVIL).decision.kind is BLOCK
        assert go(st, WSFED_EVIL).decision.kind is BLOCK

    def test_popup_may_use_saml(self):
        popup = new_page_state(PageKind.POPUP, None, ServiceId.TEAMS)
        assert popup.popup_phase is PopupPhase.BLANK
        assert go(popup, SAML).decision.kind is ALLOW


# ---------------------------------------------------------------- item 3: own-hop redirect
class TestOwnHopRedirect:
    def test_click_teams_link_then_redirect_to_first_party_authorize_stays_in_app(self):
        st = service_page()
        r = go(st, "https://teams.microsoft.com/l/meetup-join/x", user=True)
        assert r.decision.kind is ALLOW and r.state.chain_own_hop
        assert go(r.state, AUTH, typ=NavType.REDIRECT).decision.kind is ALLOW

    def test_own_hop_never_allows_third_party_or_consent(self):
        r = go(service_page(), "https://teams.microsoft.com/l/x", user=True)
        assert go(r.state, AUTH_3P, typ=NavType.REDIRECT).decision.kind is BLOCK  # D-092
        assert go(r.state, AUTH + "&prompt=consent", typ=NavType.REDIRECT).decision.kind is BROWSER

    def test_click_to_foreign_site_then_redirect_to_authorize_goes_to_browser(self):
        r = go(service_page(), EXAMPLE, user=True)
        assert r.decision.kind is BROWSER
        # Chain ended: no inherited click, so a third-party authorize is blocked (not sent out).
        assert go(r.state, AUTH_3P, typ=NavType.REDIRECT).decision.kind is BLOCK
        # A first-party one is the service's own expiry redirect (D-074) — allowed by design.
        assert go(r.state, AUTH, typ=NavType.REDIRECT).decision.kind is ALLOW

    def test_own_hop_needs_a_real_redirect(self):
        r = go(service_page(), "https://teams.microsoft.com/l/x", user=True)
        # A fresh click (not a redirect) to authorize from content is not allowed (FR-F7-17); D-092: blocked in app.
        assert go(r.state, AUTH, user=True).decision.kind is BLOCK

    def test_handoff_into_word_then_silent_sso_stays_in_app(self):
        word = new_page_state(PageKind.SERVICE, ServiceId.WORD)
        st = mark_handoff(word, parse_url(DOC), now=0.0)
        r = go(st, DOC, typ=NavType.TYPED)  # the app's own load() is reported as TYPED
        assert r.decision.kind is ALLOW and r.state.handoff_arrival and r.state.chain_own_hop
        assert go(r.state, AUTH_OFFICE, typ=NavType.REDIRECT).decision.kind is ALLOW
        # Per-service client IDs: a Word page may not complete a Teams-scoped sign-in in the app
        # (the chain carries the user's click, so it goes to the system browser instead).
        assert go(r.state, AUTH, typ=NavType.REDIRECT).decision.kind is not ALLOW

    def test_subframe_events_do_not_create_own_hop(self):
        st = service_page()
        r = go(st, "https://teams.microsoft.com/embed", user=True, frame=FrameKind.SUB)
        assert not r.state.chain_own_hop and r.state == st  # subframes never change main state
        assert go(r.state, AUTH_3P, typ=NavType.REDIRECT).decision.kind is BLOCK

    def test_teams_start_page_example(self):
        assert TEAMS.startswith("https://teams.microsoft.com")


# ---------------------------------------------------------------- item 4: smaller fixes
class TestItem4:
    def test_script_navigation_cannot_consume_app_start_token(self):
        from m365linux.domain.nav import mark_app_start

        st = mark_app_start(service_page(), parse_url(AUTH), now=0.0)
        # Same URL, but a script navigation (LINK, not the app's TYPED load): no app-start privilege.
        r = go(st, AUTH, typ=NavType.LINK)
        assert not r.state.chain_app_started
        r2 = go(st, AUTH, typ=NavType.TYPED)
        assert r2.decision.kind is ALLOW and r2.state.chain_app_started

    def test_per_service_client_ids(self):
        word_auth = parse_url(AUTH_OFFICE)
        assert cat.is_first_party_signin(word_auth, ServiceId.WORD)
        assert not cat.is_first_party_signin(word_auth, ServiceId.TEAMS)
        assert cat.is_first_party_signin(word_auth)  # global list (utility pages, popups' commit check)
        assert cat.validate_catalogue(cat.get_catalogue()) == []

    def test_dangerous_with_trailing_dots_or_spaces(self):
        from m365linux.domain.dlp import is_dangerous

        assert is_dangerous("run.sh.")
        assert is_dangerous("run.sh ..")
        assert not is_dangerous("report.pdf.")

    def test_redaction_hides_home_path_tails(self):
        from m365linux.domain.audev import redact_text

        out = redact_text("File /home/u/Documents/salary-2026.xlsx, line 3", ("/home/u",), None).text
        assert "salary" not in out and "~/<path>" in out

    def test_stamp_hides_org_hosts(self):
        from datetime import UTC, datetime

        from m365linux.domain.audev import intent, stamp
        from m365linux.domain.types import AuditType

        it = intent(AuditType.NAV_BLOCKED, ServiceId.SHAREPOINT, parse_url("https://contoso.sharepoint.com/x"))
        ev = stamp(it, datetime.now(UTC), frozenset({"contoso.sharepoint.com"}))
        assert ev.host == "<org>"
        assert stamp(it, datetime.now(UTC)).host == "contoso.sharepoint.com"


class TestPersonalAccountEndpoints:
    """Security review of D-092: MSA session endpoints have no client-id check, so they are restricted."""

    def test_login_srf_needs_a_running_sign_in(self):
        url = "https://login.live.com/login.srf?ru=https://teams.live.com/v2/"
        assert go(service_page(), url, typ=NavType.LINK).decision.kind is BLOCK

    def test_return_target_must_be_ours(self):
        s = replace(service_page(), signin_session=True)
        ok = "https://login.live.com/ppsecure/post.srf?ru=https://teams.live.com/v2/"
        evil = "https://login.live.com/ppsecure/post.srf?ru=https://evil.example/"
        assert go(s, ok, typ=NavType.FORM).decision.kind is ALLOW
        assert go(s, evil, typ=NavType.FORM).decision.kind is BLOCK


def test_personal_teams_sign_in_from_teams_live_is_allowed():
    """Round-2 trace 2026-11-28: teams.live.com's own sign-in start was blocked (unknown client ID)."""
    from m365linux.domain.nav import observe_commit
    from m365linux.domain.types import CommitEvent, FrameKind

    s, _ = observe_commit(service_page(), CommitEvent("https://teams.live.com/v2/", FrameKind.MAIN))
    url = ("https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/oauth2/v2.0/authorize"
           "?client_id=4b3e8f46-56d3-427f-b1e2-d239b2ea6bca")  # fmt: skip
    assert go(s, url, typ=NavType.LINK).decision.kind is ALLOW


class TestFederationAndMfa:
    """D-100: company sign-in pages (ADFS/Okta) and Microsoft MFA set-up pages stay in the app."""

    def in_signin(self):
        from m365linux.domain.nav import observe_commit
        from m365linux.domain.types import CommitEvent, FrameKind

        s = replace(service_page(), signin_session=True, chain_signin_allowed=True)
        s, _ = observe_commit(s, CommitEvent("https://login.microsoftonline.com/common/login", FrameKind.MAIN))
        return s

    def test_redirect_to_company_idp_and_back(self):
        from m365linux.domain.nav import observe_commit
        from m365linux.domain.types import CommitEvent, FrameKind

        s = self.in_signin()
        r = go(s, "https://sts.contoso.com/adfs/ls/?wa=wsignin1.0", typ=NavType.REDIRECT)
        assert r.decision.kind is ALLOW
        s2, _ = observe_commit(r.state, CommitEvent("https://sts.contoso.com/adfs/ls/", FrameKind.MAIN))
        assert s2.signin_session  # the user types the password there: the sign-in continues
        back = go(s2, "https://login.microsoftonline.com/login.srf", typ=NavType.FORM, user=True)
        assert back.decision.kind is ALLOW

    def test_mfa_setup_link_allowed_only_during_sign_in(self):
        assert go(self.in_signin(), "https://aka.ms/mfasetup", typ=NavType.LINK, user=True).decision.kind is ALLOW
        assert go(service_page(), "https://aka.ms/mfasetup", typ=NavType.LINK, user=True).decision.kind is BROWSER

    def test_no_sign_in_no_federation(self):
        r = go(service_page(), "https://sts.contoso.com/adfs/ls/", typ=NavType.REDIRECT)
        assert r.decision.kind is BLOCK

    def test_plain_link_click_on_idp_page_is_not_federation(self):
        r = go(self.in_signin(), "https://evil.example/", typ=NavType.LINK, user=True)
        assert r.decision.kind is BROWSER

    def test_ads_and_consent_stay_blocked_in_sign_in(self):
        s = self.in_signin()
        assert go(s, "https://ib.adnxs.com/x", typ=NavType.REDIRECT).decision.kind is BLOCK
        assert go(s, AUTH + "&prompt=consent", typ=NavType.REDIRECT).decision.kind is not ALLOW


def test_idp_page_cannot_chain_to_other_sites():
    """Security review of D-100: a script on the IdP page must not hop to a second foreign site."""
    from m365linux.domain.nav import observe_commit
    from m365linux.domain.types import CommitEvent, FrameKind

    t = TestFederationAndMfa()
    r = go(t.in_signin(), "https://sts.contoso.com/adfs/ls/", typ=NavType.REDIRECT)
    on_idp, _ = observe_commit(r.state, CommitEvent("https://sts.contoso.com/adfs/ls/", FrameKind.MAIN))
    assert go(on_idp, "https://sts.contoso.com/adfs/ls/mfa", typ=NavType.FORM, user=True).decision.kind is ALLOW
    assert go(on_idp, "https://attacker.example/phish", typ=NavType.OTHER).decision.kind is BLOCK
    assert go(on_idp, "https://attacker.example/phish", typ=NavType.REDIRECT).decision.kind is BLOCK


def test_redirect_chain_cannot_hop_past_the_idp():
    """Security review: redirects don't commit, so each hop is checked against the previous hop's host."""
    s = TestFederationAndMfa().in_signin()
    r1 = go(s, "https://sts.contoso.com/adfs/ls/", typ=NavType.REDIRECT)
    assert r1.decision.kind is ALLOW and r1.state.chain_host == "sts.contoso.com"
    assert go(r1.state, "https://attacker.example/", typ=NavType.REDIRECT).decision.kind is BLOCK
    assert go(r1.state, "https://sts.contoso.com/adfs/ls/step2", typ=NavType.REDIRECT).decision.kind is ALLOW


def test_idp_then_microsoft_then_foreign_is_blocked():
    """Security review: committed IdP → redirect to Microsoft sign-in → redirect to a foreign site must block."""
    from m365linux.domain.nav import observe_commit
    from m365linux.domain.types import CommitEvent, FrameKind

    t = TestFederationAndMfa()
    r = go(t.in_signin(), "https://sts.contoso.com/adfs/ls/", typ=NavType.REDIRECT)
    on_idp, _ = observe_commit(r.state, CommitEvent("https://sts.contoso.com/adfs/ls/", FrameKind.MAIN))
    back = go(on_idp, "https://login.microsoftonline.com/login.srf", typ=NavType.FORM, user=True)
    assert back.decision.kind is ALLOW
    # Not loaded in the app (the chain carries the user's form click, so it goes to the system browser).
    assert go(back.state, "https://attacker.example/", typ=NavType.REDIRECT).decision.kind is not ALLOW


def test_ms_signin_then_aka_ms_then_foreign_is_not_loaded_in_app():
    """Security review: aka.ms can redirect anywhere; a hop after it is not 'straight from Microsoft'."""
    s = TestFederationAndMfa().in_signin()
    r1 = go(s, "https://aka.ms/mfasetup", typ=NavType.REDIRECT)
    assert r1.decision.kind is ALLOW and r1.state.chain_left_ms
    assert go(r1.state, "https://attacker.example/", typ=NavType.REDIRECT).decision.kind is not ALLOW
