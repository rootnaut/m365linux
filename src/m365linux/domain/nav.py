"""MOD-NAV — navigation policy, the gatekeeper core (FN-NAV-01…08).

Pure functions over immutable ``NavState``. ``decide_navigation`` never raises: any internal
error becomes BLOCK + NAV_BLOCKED (fail closed, 03 §2.3).

Amendments implemented here (see 08 "Amendments from REV-008" and D-074):
- D-068 B2: same-service document ALLOW only for a hand-off arrival; otherwise the App/Browser
  setting applies.
- D-068 B3: pending tokens expire after ``TOKEN_TTL_S`` and on main-frame commit; an app-start
  match never counts as a user click.
- D-074 (Q-008 N-1): a non-click main-frame navigation from a page committed on its own
  service host to a first-party, non-consent authorize path is the service's own sign-in.
- Sign-in session: a commit on a first-party sign-in path reached through an *allowed* sign-in
  navigation starts the session (``chain_signin_allowed``), so the user can finish the steps
  after an expiry (UC-12).
"""

from __future__ import annotations

from dataclasses import replace

from m365linux.domain import catalogue as cat
from m365linux.domain.audev import intent
from m365linux.domain.tenant import derive_org_hosts, own_org_host
from m365linux.domain.types import (
    AuditIntent,
    AuditType,
    CommitEvent,
    CommitObservation,
    FrameKind,
    HandoffRejected,
    InvalidMailto,
    MailFields,
    NavContext,
    NavDecision,
    NavDecisionKind,
    NavigationEvent,
    NavResult,
    NavState,
    NavType,
    NewWindowEvent,
    NormalizedUrl,
    PageKind,
    PopupPhase,
    ServiceId,
    UtilityPurpose,
    WindowDecisionKind,
    WindowResult,
)
from m365linux.domain.url import (
    document_service,
    is_download_page,
    is_secure_default,
    office_protocol_target,
    parse_mailto,
    parse_url,
    sanitize_for_handoff,
    serialise,
)

TOKEN_TTL_S = 10.0
POPUP_BLANK_TIMEOUT_S = 5.0

ALLOW = NavDecisionKind.ALLOW
BLOCK = NavDecisionKind.BLOCK
BROWSER = NavDecisionKind.OPEN_IN_BROWSER
IN_SERVICE = NavDecisionKind.OPEN_IN_SERVICE
COMPOSE = NavDecisionKind.COMPOSE_MAIL
SIGN_OUT = NavDecisionKind.SIGN_OUT


# ---------------------------------------------------------------- FN-NAV-01
def new_page_state(
    kind: PageKind,
    service: ServiceId | None,
    opener: ServiceId | None = None,
    purpose: UtilityPurpose | None = None,
) -> NavState:
    if kind is PageKind.SERVICE and service is None:
        raise ValueError("service_page_needs_service")
    if kind is not PageKind.SERVICE and service is not None:
        raise ValueError("only_service_pages_have_service")
    if kind is PageKind.POPUP and opener is None:
        raise ValueError("popup_needs_opener")
    if kind is not PageKind.POPUP and opener is not None:
        raise ValueError("only_popups_have_opener")
    if kind is PageKind.UTILITY and purpose is None:
        raise ValueError("utility_needs_purpose")
    if kind is not PageKind.UTILITY and purpose is not None:
        raise ValueError("only_utility_has_purpose")
    return NavState(
        page_kind=kind,
        service=service,
        purpose=purpose,
        opener=opener,
        popup_phase=PopupPhase.BLANK if kind is PageKind.POPUP else None,
    )


# ---------------------------------------------------------------- helpers
def _result(
    kind: NavDecisionKind,
    state: NavState,
    parsed: NormalizedUrl | None,
    *,
    target: ServiceId | None = None,
    url: str | None = None,
    mail: MailFields | None = None,
    org_candidate: NormalizedUrl | None = None,
) -> NavResult:
    audit: tuple[AuditIntent, ...] = ()
    svc = getattr(state, "service", None) or getattr(state, "opener", None)
    if kind is BLOCK:
        audit = (intent(AuditType.NAV_BLOCKED, svc, parsed),)
    elif kind is BROWSER:
        audit = (intent(AuditType.LINK_TO_BROWSER, svc, parsed),)
    elif kind is COMPOSE:
        audit = (intent(AuditType.MAIL_COMPOSE, svc, parsed),)
    return NavResult(NavDecision(kind, target, url, mail), state, parsed, org_candidate, audit)


def _browser_or_block(click: bool, state: NavState, u: NormalizedUrl) -> NavResult:
    if click and u.scheme in ("http", "https"):
        try:
            return _result(BROWSER, state, u, url=sanitize_for_handoff(u))
        except HandoffRejected:
            return _result(BLOCK, state, u)  # e.g. 2-8 KB link: too long to hand off (D-078)
    return _result(BLOCK, state, u)


def _token_valid(state: NavState, now: float) -> bool:
    return state.token_set_at is not None and 0.0 <= now - state.token_set_at <= TOKEN_TTL_S


def _same(a: NormalizedUrl | None, b: NormalizedUrl) -> bool:
    return a is not None and a == b


_DOC_APPS = frozenset({ServiceId.WORD, ServiceId.EXCEL, ServiceId.POWERPOINT})


def _own_hosts(state: NavState, ctx: NavContext) -> frozenset[str]:
    if state.service is None:
        return frozenset()
    return cat.service_hosts(state.service, ctx.org_hosts)


def _update_chain(event: NavigationEvent, state: NavState, u: NormalizedUrl, now: float) -> NavState:
    """M1."""
    if event.nav_type is NavType.REDIRECT and state.last_main_nav_type is not None:
        return replace(state, last_main_nav_type=event.nav_type)
    # Tokens belong to the app's own load() request, which the engine reports as TYPED; a script
    # navigation to the same URL (LINK/OTHER/FORM) can never consume them (security review item 4).
    valid = _token_valid(state, now) and event.nav_type is NavType.TYPED
    app_started = valid and _same(state.pending_app_url, u)
    handoff = valid and _same(state.pending_handoff_url, u) and not app_started
    # TYPED navigations only come from the app itself (no address bar): never a user click.
    user = event.user_initiated and event.nav_type is not NavType.TYPED
    click = (user or handoff) and not app_started  # D-068 B3
    return replace(
        state,
        chain_click=click,
        chain_app_started=app_started,
        handoff_arrival=handoff,
        chain_signin_allowed=False,
        chain_own_hop=False,
        pending_app_url=None,
        pending_handoff_url=None,
        token_set_at=None,
        last_main_nav_type=event.nav_type,
        chain_host=None,
        chain_left_ms=state.committed_host not in cat.SIGNIN_HOSTS,
    )


# ---------------------------------------------------------------- FN-NAV-02
def decide_navigation(event: NavigationEvent, state: NavState, ctx: NavContext) -> NavResult:
    try:
        return _decide(event, state, ctx)
    except Exception:
        # Fail closed and forget everything: no click, hop or token may outlive an error (D-078 item 1).
        if isinstance(state, NavState):  # garbage state: still BLOCK
            state = _reset_all(state)
        return _result(BLOCK, state, None)


def _decide(event: NavigationEvent, state: NavState, ctx: NavContext) -> NavResult:
    # Office's "Open in Desktop App" (ms-excel:ofe|…|u|<file>), which the strict parser refuses: there is no desktop
    # Office here, so a clicked one for an own-organisation file opens that file in its app (owner 2026-12-22).
    inner = office_protocol_target(event.url)
    if inner is not None:
        kept = state if event.frame is FrameKind.SUB else _end_chain(state)  # the page itself does not move
        doc = document_service(inner, ctx.org_hosts)
        if doc is None or not event.user_initiated or event.nav_type is NavType.TYPED:
            return _result(BLOCK, kept, inner)
        # web=1: SharePoint shows the file in its web app; the bare file address may send the file instead.
        if "web=1" not in inner.query.split("&"):
            inner = parse_url(serialise(inner) + ("&" if inner.query else "?") + "web=1")
        if ctx.office_in_app:
            return _result(IN_SERVICE, kept, inner, target=doc, url=serialise(inner))
        return _browser_or_block(True, kept, inner)
    try:
        u = parse_url(event.url)
    except Exception:
        if event.frame is FrameKind.SUB:
            return _result(BLOCK, state, None)  # a subframe never changes the main-frame chain
        return _result(BLOCK, _reset_all(state), None)
    if event.frame is FrameKind.SUB:
        return _decide_subframe(event, state, ctx, u)
    if cat.is_ad_host(u):  # ads never load, and never reach the browser either (D-100)
        return _result(BLOCK, _end_chain(state), u)
    st = _update_chain(event, state, u, ctx.now)
    r = _decide_main(st, ctx, u, event)
    if r.decision.kind is not ALLOW:
        # The page does not move: nothing of this chain may carry over to a later redirect.
        return replace(r, state=_end_chain(r.state))
    # Every allowed hop records its real host; leaving Microsoft's sign-in hosts is remembered for the chain.
    left = r.state.chain_left_ms or u.host not in cat.SIGNIN_HOSTS
    r = replace(r, state=replace(r.state, chain_host=u.host, chain_left_ms=left))
    if st.service is not None and (u.host in _own_hosts(st, ctx) or st.handoff_arrival):
        return replace(r, state=replace(r.state, chain_own_hop=True))
    return r


def _end_chain(state: NavState) -> NavState:
    return replace(
        state,
        chain_click=False,
        chain_app_started=False,
        handoff_arrival=False,
        chain_signin_allowed=False,
        chain_own_hop=False,
        last_main_nav_type=None,
        chain_host=None,
        chain_left_ms=False,
    )


def _reset_all(state: NavState) -> NavState:
    """End the chain and drop pending app-start / hand-off tokens."""
    return replace(_end_chain(state), pending_app_url=None, pending_handoff_url=None, token_set_at=None)


def _decide_subframe(event: NavigationEvent, state: NavState, ctx: NavContext, u: NormalizedUrl) -> NavResult:
    if cat.is_ad_host(u):  # S-ads (D-095): ad networks never load (privacy, NFR-PRIV-02)
        return _result(BLOCK, state, u)
    if event.user_initiated:  # S0
        if is_download_page(u, ctx.org_hosts):  # S0d: "Download a copy" in an Office frame: the frame gets the file
            return _result(ALLOW, state, u)
        if state.service is not None and is_secure_default(u):
            if cat.is_allowed_subframe(u, state.service) or u.host in _own_hosts(state, ctx):
                return _result(ALLOW, state, u)
        as_click = replace(state, chain_click=True, chain_app_started=False, handoff_arrival=False)
        r = _decide_main(as_click, ctx, u, event, subframe_click=True)
        # Keep the hand-offs (mail compose, own documents, e.g. from Teams' Files tab); any other click only
        # navigates the frame and follows the frame rules below, never the browser (D-095: ad frames).
        doc_to_browser = r.decision.kind is BROWSER and document_service(u, ctx.org_hosts) is not None
        if r.decision.kind in (COMPOSE, IN_SERVICE) or doc_to_browser:
            return replace(r, state=state)
    if u.scheme == "about" and u.path in ("blank", "srcdoc"):  # S1
        return _result(ALLOW, state, u)
    if u.scheme not in ("http", "https") or not is_secure_default(u):  # S1/S2
        return _result(BLOCK, state, u)
    if cat.is_consent_request(u) or cat.is_browser_only(u):  # S3
        return _result(BLOCK, state, u)
    if cat.is_sign_in_host(u):  # S4
        if cat.is_sign_in_path(u) and cat.is_first_party_signin(u):
            return _result(ALLOW, state, u)
        return _result(BLOCK, state, u)
    return _result(ALLOW, state, u)  # S6: tenant-controlled embedded content (CON-12)


def _decide_main(
    st: NavState,
    ctx: NavContext,
    u: NormalizedUrl,
    event: NavigationEvent,
    *,
    subframe_click: bool = False,
) -> NavResult:
    click = st.chain_click

    # M2u — UTILITY pages: clicks never apply.
    if st.page_kind is PageKind.UTILITY:
        return _decide_utility(st, ctx, u, event)
    # M2 — sandbox check page.
    if st.page_kind is PageKind.BLANK_CHECK:
        ok = u.scheme == "about" and u.path == "blank"
        return _result(ALLOW if ok else BLOCK, st, u)
    # M3
    if u.scheme == "about":
        ok = u.path == "blank" and st.page_kind is PageKind.POPUP and st.popup_phase is PopupPhase.BLANK
        return _result(ALLOW if ok else BLOCK, st, u)
    if u.scheme not in ("http", "https", "mailto"):
        return _result(BLOCK, st, u)
    # M4
    if u.scheme == "mailto":
        if not click:
            return _result(BLOCK, st, u)
        try:
            mail = parse_mailto(event.url)
        except InvalidMailto:
            return _result(BLOCK, st, u)
        return _result(COMPOSE, st, u, target=ServiceId.OUTLOOK, mail=mail)
    # M5
    if not is_secure_default(u):
        return _browser_or_block(click, st, u)
    # M6, M7
    if cat.is_consent_request(u) or cat.is_browser_only(u):
        return _browser_or_block(click, st, u)
    # M8 — sign-in host
    if cat.is_sign_in_host(u):
        return _decide_signin(st, ctx, u, event, click)
    # M8h/M8f — inside a running sign-in (D-100): Microsoft's MFA/recovery helper pages (also by click),
    # and the organisation's own sign-in page (federation: ADFS, Okta, …) reached by redirect, form or
    # script — never by an ordinary link click. Only a sign-in started on Microsoft's host gets here.
    if st.signin_session and is_secure_default(u):
        federated = event.nav_type in (NavType.REDIRECT, NavType.FORM, NavType.OTHER)
        # Security review of D-100: into the organisation's sign-in page only straight from Microsoft's sign-in
        # page; once there, only steps on that same site (back to Microsoft is M8). No chains to other sites.
        prev = st.chain_host or st.committed_host  # the host that actually issued this hop
        # Straight from Microsoft's sign-in, with nothing else (aka.ms, a foreign page) earlier in the chain.
        on_ms_signin = prev in cat.SIGNIN_HOSTS and not st.chain_left_ms
        same_idp = prev is not None and u.host == prev
        idp_step = federated and cat.service_for_url(u, ctx.org_hosts) is None and (on_ms_signin or same_idp)
        if idp_step or cat.is_signin_helper(u):
            return _result(ALLOW, replace(st, chain_signin_allowed=True), u)
    # M9 — popup page (non-sign-in host)
    if st.page_kind is PageKind.POPUP:
        # M9d — a pop-out of an Office app loading one of that app's own-organisation documents (the start page
        # opens a blank window, then points it at the file): the file opens in the app's tab.
        if ctx.office_in_app and st.opener is not None and document_service(u, ctx.org_hosts) is st.opener:
            return _result(IN_SERVICE, st, u, target=st.opener, url=event.url)
        opener_hosts = cat.service_hosts(st.opener, ctx.org_hosts) if st.opener else frozenset()
        if u.host in opener_hosts:
            return _result(ALLOW, st, u)
        return _browser_or_block(click, st, u)
    # M10s (removed 2026-12-22): Teams wraps chat links, and its "Open in browser", in its Safe Links page; the owner
    # wants that menu item to reach the browser, so a wrapped own-organisation document goes there like any chat link
    # (M13, through Microsoft's link check). "Open in Desktop App" (ms-excel:…) opens it in the app instead.
    # M10 / M10b — own-organisation documents
    doc = document_service(u, ctx.org_hosts)
    if doc is not None:
        if click:
            if doc is st.service and (st.handoff_arrival or ctx.office_in_app):  # D-068 B2
                return _result(ALLOW, st, u)
            if ctx.office_in_app:
                return _result(IN_SERVICE, st, u, target=doc, url=event.url)
            return _result(BROWSER, st, u, url=sanitize_for_handoff(u))
        if not ctx.office_in_app:
            return _result(BLOCK, st, u)
    # M10r — a document of the organisation shown in Word, Excel or PowerPoint moves on its own (SharePoint's sign-in
    # posts back to the organisation, which sends the page on to the document): only between the organisation's
    # addresses, or from Microsoft's sign-in back to them; never by a click (owner 2026-12-15). A server redirect in the
    # app's own hand-off is no click either: a file handed over first visits SharePoint's sign-in step (2026-12-22).
    org = ctx.org_hosts
    own_handoff = st.handoff_arrival and event.nav_type is NavType.REDIRECT
    if org is not None and ctx.office_in_app and (not click or own_handoff) and st.service in _DOC_APPS:
        org_own = frozenset((org.site_host, org.my_host))
        if u.host in org_own and (st.chain_host or st.committed_host) in org_own | cat.SIGNIN_HOSTS:
            return _result(ALLOW, st, u)
    # M11 — current service host
    owner = cat.service_for_url(u, ctx.org_hosts)
    if owner is not None and owner is st.service and not subframe_click:
        return _result(ALLOW, st, u)
    # M12 — other catalogue service
    if owner is not None and owner is not st.service:
        if click:
            return _result(IN_SERVICE, st, u, target=owner, url=event.url)
        return _result(BLOCK, st, u)
    # M13
    return _browser_or_block(click, st, u)


def _decide_signin(st: NavState, ctx: NavContext, u: NormalizedUrl, event: NavigationEvent, click: bool) -> NavResult:
    """M8."""
    if cat.is_sign_in_path(u) and cat.is_first_party_signin(u, st.service or st.opener):
        # D-074: the page must be committed on its own service's *catalogue* host (not an org host).
        own = (
            st.service is not None
            and st.committed_host is not None
            and st.committed_host in cat.get_service(st.service).hosts
        )
        popup_ok = st.page_kind is PageKind.POPUP and st.popup_phase in (
            PopupPhase.BLANK,
            PopupPhase.SIGNIN_COMMITTED,
        )
        # A fresh popup may start a sign-in, never a logout: a clicked target=_blank logout link would sign the
        # user out at Microsoft from inside the app (security review 2026-11-30).
        started = st.signin_session or st.chain_app_started or (popup_ok and not cat.is_logout_path(u))
        if cat.is_restricted_signin_path(u):
            # SAML / WS-Fed / logout: no client-id check exists, so only app/popup-started flows or a
            # running sign-in session, and every return address must stay on our own hosts.
            if started and cat.return_targets_ok(u):
                return _result(ALLOW, replace(st, chain_signin_allowed=True), u)
            if _service_logout(st, ctx, u, event):
                return _result(SIGN_OUT, st, u)
            return _browser_or_block(click, st, u)
        own_redirect = event.nav_type is NavType.REDIRECT and not click and own
        own_signin_start = not click and own and cat.is_authorize_path(u)  # D-074 (Q-008 N-1)
        # A server redirect from an allowed step on the page's own service host (e.g. a clicked
        # Teams link, or a hand-off into SharePoint, that needs a silent first-party sign-in).
        own_hop_redirect = event.nav_type is NavType.REDIRECT and st.chain_own_hop and cat.is_authorize_path(u)
        # A page on the organisation's SharePoint (the SharePoint/OneDrive tab, or a document in Word) renewing its
        # sign-in: SharePoint's own client id, back to the organisation's addresses only, never by a click
        # (owner 2026-12-15: the SharePoint tab stayed white). Same rule as the download helper (ADR-0018).
        org = ctx.org_hosts
        org_own = frozenset((org.site_host, org.my_host)) if org is not None else frozenset()
        org_renewal = (
            not click
            and st.committed_host in org_own
            and cat.is_first_party_signin(u, ServiceId.SHAREPOINT)
            and cat.return_targets_ok(u, org_own)
        )
        if started or own_redirect or own_signin_start or own_hop_redirect or org_renewal:
            return _result(ALLOW, replace(st, chain_signin_allowed=True), u)
    # A sign-in step we don't recognise stays in the app, blocked (and traced), never the browser (D-092).
    return _result(BLOCK, st, u)


def _service_logout(st: NavState, ctx: NavContext, u: NormalizedUrl, event: NavigationEvent) -> bool:
    """A service tab's own "Sign out" (Teams, Outlook menu). The page never loads the logout address: the app
    runs its full sign-out (Microsoft logout from its own page, local wipe, restart), so the account really
    changes. Only the service's own script or redirect may issue it: a logout *link* (say, posted in a chat)
    keeps going to the browser, so nobody can wipe the session with a message."""
    issuer = st.chain_host or st.committed_host
    return (
        st.page_kind is PageKind.SERVICE
        and event.nav_type is not NavType.LINK
        and cat.is_logout_path(u)
        and issuer in _own_hosts(st, ctx)
    )


def _decide_utility(st: NavState, ctx: NavContext, u: NormalizedUrl, event: NavigationEvent) -> NavResult:
    """M2u — hidden helper pages (sign-out, organisation lookup, file download)."""
    if st.purpose is UtilityPurpose.DOWNLOAD:
        return _decide_download(st, ctx, u)
    lookup = st.purpose is UtilityPurpose.ORG_LOOKUP
    if st.chain_app_started and event.nav_type is not NavType.REDIRECT:
        # The app-started target itself — only the fixed addresses for this purpose (defence in depth).
        expected = (cat.ORG_LOOKUP_URL, cat.ORG_SITE_LOOKUP_URL) if lookup else (cat.sign_out_url(),)
        try:
            ok = any(u == parse_url(e) for e in expected)
        except Exception:
            ok = False
        return _result(ALLOW if ok else BLOCK, st, u)
    # The launcher's sign-in answers with a form post to the launcher, whose page moves on by script: in the
    # hidden lookup page, a step from a page still on the launcher or the sign-in continues the app's chain.
    prev = st.chain_host or st.committed_host
    if not (st.chain_app_started or (lookup and prev in cat.LAUNCHER_HOSTS | cat.SIGNIN_HOSTS)):
        return _result(BLOCK, st, u)
    if st.purpose is UtilityPurpose.SIGN_OUT and cat.is_sign_out_url(u):
        return _result(ALLOW, st, u)
    if lookup and _is_org_candidate(u, prev):
        return _result(BLOCK, st, u, org_candidate=u)  # never rendered (D-065 B5)
    if cat.is_sign_in_host(u) and is_secure_default(u) and not cat.is_consent_request(u):
        back = cat.LAUNCHER_HOSTS if lookup else frozenset()
        if cat.is_sign_in_path(u) and cat.is_first_party_signin(u) and cat.return_targets_ok(u, back):
            return _result(ALLOW, replace(st, chain_signin_allowed=True), u)
    # The launcher and service hosts reached inside the app-started chain (e.g. office.com → *.cloud.microsoft)
    if lookup and is_secure_default(u) and (u.host in cat.LAUNCHER_HOSTS or cat.service_for_url(u, None)):
        return _result(ALLOW, st, u)
    return _result(BLOCK, st, u)


def _decide_download(st: NavState, ctx: NavContext, u: NormalizedUrl) -> NavResult:
    """M2u (ADR-0018): the page that fetches a file of the organisation stays on the organisation's two addresses
    and on Microsoft's sign-in back to them (SharePoint signs in with a form post to its own address)."""
    org = ctx.org_hosts
    own = frozenset((org.site_host, org.my_host)) if org is not None else frozenset()
    if not own or not is_secure_default(u):
        return _result(BLOCK, st, u)
    if u.host in own:
        return _result(ALLOW, st, u)
    if (
        cat.is_sign_in_path(u)
        and not cat.is_consent_request(u)
        and cat.is_first_party_signin(u, ServiceId.SHAREPOINT)
        and cat.return_targets_ok(u, own)
    ):
        return _result(ALLOW, replace(st, chain_signin_allowed=True), u)
    return _result(BLOCK, st, u)


def _is_org_candidate(u: NormalizedUrl, prev: str | None) -> bool:
    """<t>-my.sharepoint.com (same strict rule as MOD-TENANT, no second copy), or an organisation's own address
    straight from the launcher: never from the sign-in, which sends federated accounts to their own sign-in page."""
    try:
        derive_org_hosts(u)
    except Exception:
        return prev in cat.LAUNCHER_HOSTS and own_org_host(u) is not None
    return True


# ---------------------------------------------------------------- FN-NAV-03
def decide_new_window(event: NewWindowEvent, opener: NavState, ctx: NavContext) -> WindowResult:
    try:
        return _new_window(event, opener, ctx)
    except Exception:
        return WindowResult(WindowDecisionKind.BLOCK, audit=(intent(AuditType.NAV_BLOCKED, opener.service, None),))


def _new_window(event: NewWindowEvent, opener: NavState, ctx: NavContext) -> WindowResult:
    svc = opener.service

    def block(u: NormalizedUrl | None = None) -> WindowResult:
        return WindowResult(WindowDecisionKind.BLOCK, audit=(intent(AuditType.NAV_BLOCKED, svc, u),))

    if not event.user_initiated or opener.page_kind is not PageKind.SERVICE or svc is None:
        return block()
    if event.url in ("", "about:blank"):
        return WindowResult(WindowDecisionKind.OPEN_POPUP, popup_state=new_page_state(PageKind.POPUP, None, svc))
    try:
        u = parse_url(event.url)
    except Exception:
        return block()
    if cat.is_ad_host(u):  # clicking an ad opens a window to the ad network: never the browser (D-100)
        return block(u)

    def browser() -> WindowResult:
        return WindowResult(
            WindowDecisionKind.OPEN_IN_BROWSER,
            url=sanitize_for_handoff(u),
            audit=(intent(AuditType.LINK_TO_BROWSER, svc, u),),
        )

    if u.scheme == "https" and is_secure_default(u) and cat.is_sign_in_host(u):
        if cat.is_sign_in_path(u) and cat.is_first_party_signin(u, svc) and not cat.is_consent_request(u):
            return WindowResult(WindowDecisionKind.OPEN_POPUP, popup_state=new_page_state(PageKind.POPUP, None, svc))
    # Everything else: the same rules as a clicked main-frame link (one copy of the gatekeeper).
    as_click = replace(opener, chain_click=True, chain_app_started=False, handoff_arrival=False, signin_session=False)
    r = _decide_main(as_click, ctx, u, NavigationEvent(event.url, FrameKind.MAIN, NavType.LINK, True))
    k = r.decision.kind
    if k is COMPOSE:
        return WindowResult(
            WindowDecisionKind.COMPOSE_MAIL, target_service=ServiceId.OUTLOOK, mail=r.decision.mail, audit=r.audit
        )
    if k is IN_SERVICE:
        return WindowResult(
            WindowDecisionKind.OPEN_IN_SERVICE, url=r.decision.url, target_service=r.decision.target_service
        )
    if k is ALLOW and svc is document_service(u, ctx.org_hosts):
        # An own-organisation document of the opener's app (PowerPoint's start page opens files in a new
        # window): a pop-out could never load the organisation's address (M9), so it opens in the app's tab.
        return WindowResult(WindowDecisionKind.OPEN_IN_SERVICE, url=event.url, target_service=svc)
    if k is ALLOW:
        # A pop-out of the opener's own app (Outlook "open in new window", Teams pop-out chat) stays in
        # the app as a popup window (D-098, supersedes D-027; teams-for-linux #3203).
        return WindowResult(WindowDecisionKind.OPEN_POPUP, popup_state=new_page_state(PageKind.POPUP, None, svc))
    if k is BLOCK or u.scheme not in ("http", "https"):
        return block(u)
    return browser()


# ---------------------------------------------------------------- FN-NAV-04 / 05
def popup_timeout(state: NavState, elapsed_s: float) -> tuple[bool, tuple[AuditIntent, ...]]:
    if state.page_kind is not PageKind.POPUP:
        raise ValueError("not_a_popup")
    close = state.popup_phase is PopupPhase.BLANK and elapsed_s >= POPUP_BLANK_TIMEOUT_S
    return close, ((intent(AuditType.POPUP_CLOSED, state.opener, None),) if close else ())


def should_show_popup(state: NavState) -> bool:
    if state.page_kind is not PageKind.POPUP:
        raise ValueError("not_a_popup")
    return state.popup_phase is PopupPhase.SIGNIN_COMMITTED


# ---------------------------------------------------------------- FN-NAV-06
def observe_commit(state: NavState, event: CommitEvent) -> tuple[NavState, CommitObservation | None]:
    if event.frame is FrameKind.SUB:
        return state, None
    try:
        u = parse_url(event.url)
    except Exception:
        return state, None
    on_signin = cat.is_sign_in_path(u) and cat.is_first_party_signin(u)
    popup_ok = state.page_kind is PageKind.POPUP and state.popup_phase in (
        PopupPhase.BLANK,
        PopupPhase.SIGNIN_COMMITTED,
    )
    session = state.signin_session
    if on_signin and (state.chain_app_started or popup_ok or state.signin_session or state.chain_signin_allowed):
        session = True
    elif state.signin_session and state.chain_signin_allowed and cat.service_for_url(u, None) is None:
        session = True  # on a federation / MFA page reached inside the sign-in: the sign-in continues (D-100)
    elif not cat.is_sign_in_host(u):
        session = False
    phase = state.popup_phase
    own_app = state.opener is not None and u.host in cat.get_service(state.opener).hosts
    if state.page_kind is PageKind.POPUP and phase is PopupPhase.BLANK and (on_signin or own_app):
        phase = PopupPhase.SIGNIN_COMMITTED  # i.e. "committed on an allowed page: show it" (D-098)
    new = replace(
        state,
        committed_host=u.host or None,
        last_main_nav_type=None,
        chain_host=None,
        chain_click=False,
        handoff_arrival=False,
        pending_app_url=None,
        pending_handoff_url=None,
        token_set_at=None,
        signin_session=session,
        popup_phase=phase,
    )
    if state.page_kind is PageKind.UTILITY:
        return new, None
    obs = CommitObservation(
        service=state.service if state.page_kind is PageKind.SERVICE else state.opener,
        page_kind=state.page_kind,
        url=u,
        on_signin_path=cat.is_sign_in_path(u),
        app_started=state.chain_app_started,
    )
    return new, obs


# ---------------------------------------------------------------- FN-NAV-07 / 08
def mark_app_start(state: NavState, url: NormalizedUrl, *, now: float) -> NavState:
    return replace(state, pending_app_url=url, pending_handoff_url=None, token_set_at=now)


def mark_handoff(state: NavState, url: NormalizedUrl, *, now: float) -> NavState:
    return replace(state, pending_handoff_url=url, pending_app_url=None, token_set_at=now)
