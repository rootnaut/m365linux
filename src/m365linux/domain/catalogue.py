"""MOD-CAT — Service Catalogue (FN-CAT-01…12). The only module that contains Microsoft addresses.

Values marked ``# R2`` are [Unverified] and are confirmed with SPIKE-001 round 2 traces
(D-073). A wrong value fails closed: the page is blocked or sent to the browser.
"""

from __future__ import annotations

from functools import lru_cache

from m365linux.domain.types import (
    Catalogue,
    NormalizedUrl,
    OrgHosts,
    Origin,
    ServiceDefinition,
    ServiceId,
    SignInConfig,
    SuffixEntry,
    UnknownService,
)
from m365linux.domain.url import (
    is_secure_default,
    parse_url,
    path_segments,
    query_params,
)

WILDCARD = "*"  # one whole path segment (tenant id / name / "common" / "organizations")
EXACT = "$"  # last pattern segment: path must have exactly the preceding segments


def _o(host: str) -> Origin:
    return Origin("https", host, 443)


def _svc(
    sid: ServiceId,
    name: str,
    start: str,
    hosts: set[str],
    sub: set[str],
    perm: set[str],
    needs_org: bool = False,
    may_suspend: bool = True,
) -> ServiceDefinition:
    return ServiceDefinition(
        id=sid,
        name=name,
        icon_key=sid.value,
        start_url=start,
        hosts=frozenset(hosts),
        subframe_hosts=frozenset(sub),
        permission_origins=frozenset(_o(h) for h in perm),
        needs_org=needs_org,
        may_suspend=may_suspend,
    )


_OFFICE_SUB = {"res.cdn.office.net", "word-edit.officeapps.live.com", "excel.officeapps.live.com",
               "powerpoint.officeapps.live.com", "word-view.officeapps.live.com"}  # R2  # fmt: skip

# Start URLs for OneDrive/SharePoint are templates filled with the confirmed org hosts.
ORG_SITE_SUFFIX = ".sharepoint.com"  # <tenant>.sharepoint.com
ORG_MY_SUFFIX = "-my.sharepoint.com"  # <tenant>-my.sharepoint.com
ORG_SITE_PLACEHOLDER = "{site_host}"
ORG_MY_PLACEHOLDER = "{my_host}"
# App-started ORG_LOOKUP page: Microsoft 365's launcher sends a signed-in work account to its OneDrive,
# <t>-my.sharepoint.com or the organisation's own address; for an own address, then to its SharePoint.
ORG_LOOKUP_URL = "https://www.office.com/launch/onedrive"  # R2 (R8-2)
ORG_SITE_LOOKUP_URL = "https://www.office.com/launch/sharepoint"
# The launcher signs in with form_post back to itself (www.office.com/landingv2) [Verified 2026-12-14], and
# Microsoft moves its home between these addresses. Only the hidden lookup page ever loads them.
LAUNCHER_HOSTS = frozenset({"www.office.com", "www.microsoft365.com", "m365.cloud.microsoft"})

_OUTLOOK_HOSTS = {"outlook.office.com", "outlook.cloud.microsoft", "outlook.office365.com", "outlook.live.com"}

_SERVICES = {
    ServiceId.TEAMS: _svc(
        ServiceId.TEAMS, "Teams", "https://teams.microsoft.com/v2/",
        {"teams.microsoft.com", "teams.cloud.microsoft", "teams.live.com"},
        # Outlook: Teams' Calendar is Outlook's hosted calendar in a frame; a click there must stay in the frame,
        # not move the calendar into the Outlook tab, where it fails without its Teams parent.
        {"statics.teams.cdn.office.net", "res.cdn.office.net"} | _OUTLOOK_HOSTS,
        {"teams.microsoft.com", "teams.cloud.microsoft", "teams.live.com"}, may_suspend=False),
    ServiceId.OUTLOOK: _svc(
        ServiceId.OUTLOOK, "Outlook", "https://outlook.office.com/mail/",
        _OUTLOOK_HOSTS,
        {"res.cdn.office.net"},
        _OUTLOOK_HOSTS,
        may_suspend=False),
    ServiceId.WORD: _svc(ServiceId.WORD, "Word", "https://word.cloud.microsoft/",
                         {"word.cloud.microsoft"}, _OFFICE_SUB, set()),
    ServiceId.EXCEL: _svc(ServiceId.EXCEL, "Excel", "https://excel.cloud.microsoft/",
                          {"excel.cloud.microsoft"}, _OFFICE_SUB, set()),  # R2
    ServiceId.POWERPOINT: _svc(ServiceId.POWERPOINT, "PowerPoint", "https://powerpoint.cloud.microsoft/",
                               {"powerpoint.cloud.microsoft"}, _OFFICE_SUB, set()),  # R2
    ServiceId.ONEDRIVE: _svc(ServiceId.ONEDRIVE, "OneDrive", "https://" + ORG_MY_PLACEHOLDER + "/",
                             set(), _OFFICE_SUB, set(), needs_org=True),
    ServiceId.SHAREPOINT: _svc(ServiceId.SHAREPOINT, "SharePoint", "https://" + ORG_SITE_PLACEHOLDER + "/",
                               set(), _OFFICE_SUB, set(), needs_org=True),
}  # fmt: skip

_SIGNIN = SignInConfig(
    hosts=frozenset({"login.microsoftonline.com", "login.microsoft.com", "login.live.com"}),  # live: personal (D-092)
    paths=(  # /kmsi/$: the "Stay signed in?" form posts to the root, without a tenant
        "/*/oauth2/authorize", "/*/oauth2/v2.0/authorize", "/*/oauth2/logout", "/*/oauth2/v2.0/logout",
        "/*/login", "/*/saml2", "/*/wsfed", "/*/reprocess", "/*/sas", "/*/kmsi", "/kmsi/$", "/*/fido",
        "/*/bridge/fido",  # passkey / security-key step on login.microsoft.com [Verified trace 2026-12-17]
        "/*/federation", "/*/resume", "/savedusers/$", "/appverify/$", "/forgetuser/$", "/*/uxlogout",
        "/oauth20_authorize.srf/$", "/ppsecure/post.srf/$", "/login.srf/$",  # personal accounts (D-092), R2
        "/Me.htm/$", "/Me.srf/$",  # account probe frame used by both account kinds (D-075)
    ),  # R2: complete list from round-2 traces
    authorize_paths=("/*/oauth2/authorize", "/*/oauth2/v2.0/authorize", "/oauth20_authorize.srf/$"),
    consent_path_segments=frozenset({"adminconsent"}),
    consent_prompt_tokens=frozenset({"consent", "admin_consent"}),
    first_party_client_ids=frozenset({
        "5e3ce6c0-2b1f-4285-8d4b-75ee78787346",  # Teams web client
        "1fec8e78-bce4-4aaf-ab1b-5451cc387264",  # Teams (desktop/web shell)
        "4b3e8f46-56d3-427f-b1e2-d239b2ea6bca",  # Teams for personal accounts (teams.live.com) [Verified trace, D-092]
        "9199bf20-a13f-4107-85dc-02114787ef48",  # One Outlook Web
        "00000002-0000-0ff1-ce00-000000000000",  # Office 365 Exchange Online (OWA)
        "4765445b-32c6-49b0-83e6-1d93765276ca",  # OfficeHome
        "00000003-0000-0ff1-ce00-000000000000",  # Office 365 SharePoint Online
        "d3590ed6-52b3-4102-aeff-aad2292ab01c",  # Microsoft Office
        "2821b473-fe24-4c86-ba16-62834d6e80c3",  # Office web apps (Word/Excel/PowerPoint) [Verified trace, D-095]
        # Office365 Shell WCSS-Client: the Microsoft 365 shell's hidden token frame in Excel documents [Verified trace,
        # 2026-12-19]. Not in any service's own list: it only ever signs in from a frame.
        "89bee1f7-5e6e-4d8a-9f3d-ecd601259da7",
    }),  # R2: confirm against round-2 traces
    sign_out_url="https://login.microsoftonline.com/common/oauth2/v2.0/logout",
)  # fmt: skip

# Which first-party client IDs each service's pages may complete a sign-in for (security review
# item 4: an embedded app in Teams can't start an Outlook-scoped sign-in). R2: confirm with traces.
_TEAMS_IDS = frozenset({"5e3ce6c0-2b1f-4285-8d4b-75ee78787346", "1fec8e78-bce4-4aaf-ab1b-5451cc387264",
                        "4b3e8f46-56d3-427f-b1e2-d239b2ea6bca"})  # fmt: skip
_OUTLOOK_IDS = frozenset({"9199bf20-a13f-4107-85dc-02114787ef48", "00000002-0000-0ff1-ce00-000000000000"})
_OFFICE_IDS = frozenset({
    "4765445b-32c6-49b0-83e6-1d93765276ca", "d3590ed6-52b3-4102-aeff-aad2292ab01c",
    "00000003-0000-0ff1-ce00-000000000000", "2821b473-fe24-4c86-ba16-62834d6e80c3",
})  # fmt: skip
_CLIENTS_BY_SERVICE: dict[ServiceId, frozenset[str]] = {
    ServiceId.TEAMS: _TEAMS_IDS,
    ServiceId.OUTLOOK: _OUTLOOK_IDS,
    ServiceId.WORD: _OFFICE_IDS,
    ServiceId.EXCEL: _OFFICE_IDS,
    ServiceId.POWERPOINT: _OFFICE_IDS,
    ServiceId.ONEDRIVE: _OFFICE_IDS,
    ServiceId.SHAREPOINT: _OFFICE_IDS,
}

_BROWSER_ONLY = (
    ("login.microsoftonline.com", "/common/oauth2/deviceauth"),
    ("login.microsoftonline.com", "/*/oauth2/deviceauth"),
    ("microsoft.com", "/devicelogin"),
    ("www.microsoft.com", "/devicelogin"),
    ("aka.ms", "/devicelogin"),
    ("forms.office.com", "/"),
    ("forms.cloud.microsoft", "/"),
    ("sway.office.com", "/"),
    ("sway.cloud.microsoft", "/"),
)

_SUFFIXES = (SuffixEntry(".cdn.office.net", "Microsoft 365 static assets (scripts, fonts, images)"),)

# Deny-list (FN-CAT-03) + pinned subset of the Public Suffix List relevant to Microsoft hosts.
# A full pinned PSL copy is added at packaging time (M7).
_SUFFIX_DENYLIST = frozenset({
    ".sharepoint.com", ".azurewebsites.net", ".blob.core.windows.net", ".onmicrosoft.com",
    ".microsoft.com", ".office.com", ".live.com", ".cloud.microsoft", ".microsoft",
    ".com", ".net", ".org", ".io", ".app", ".dev", ".cloud", ".windows.net", ".azureedge.net",
    ".azurefd.net", ".trafficmanager.net", ".cloudapp.net", ".github.io",
})  # fmt: skip
# Microsoft's and shared hosting domains: never an organisation's own SharePoint address (MOD-TENANT).
NOT_ORG_SUFFIXES = (
    *(s for s in _SUFFIX_DENYLIST if s.count(".") > 1 or s == ".microsoft"),
    ".office.net", ".office365.com", ".outlook.com", ".microsoftonline.com", ".msauth.net", ".msftauth.net",
    ".windows.com", ".skype.com",
)  # fmt: skip

_COMPOSE = "https://outlook.office.com/mail/deeplink/compose?to={to}&cc={cc}&bcc={bcc}&subject={subject}&body={body}"

_CATALOGUE = Catalogue(
    services=_SERVICES,
    signin=_SIGNIN,
    browser_only=_BROWSER_ONLY,
    suffixes=_SUFFIXES,
    suffix_denylist=_SUFFIX_DENYLIST,
    compose_template=_COMPOSE,
)


# ---------------------------------------------------------------- pattern helpers
def _split(pattern: str) -> tuple[tuple[str, ...], bool]:
    segs = path_segments(pattern)
    if segs and segs[-1] == EXACT:
        return segs[:-1], True
    return segs, False


def _segments_match(have: tuple[str, ...], pattern: str) -> bool:
    """Whole-segment prefix match; ``*`` = any one segment; trailing ``$`` = exact length."""
    want, exact = _split(pattern)
    if len(have) < len(want) or (exact and len(have) != len(want)):
        return False
    return all(w in (WILDCARD, h) for w, h in zip(want, have, strict=False))


def _patterns_overlap(a: str, b: str) -> bool:
    """Conservative: True if some path could match both patterns (``*`` overlaps everything)."""
    sa, ea = _split(a)
    sb, eb = _split(b)
    if ea and eb and len(sa) != len(sb):
        return False
    if ea and len(sb) > len(sa):
        return False
    if eb and len(sa) > len(sb):
        return False
    n = min(len(sa), len(sb))
    return all(WILDCARD in (x, y) or x == y for x, y in zip(sa[:n], sb[:n], strict=True))


# ---------------------------------------------------------------- FN-CAT
def get_catalogue() -> Catalogue:
    """FN-CAT-01."""
    return _CATALOGUE


def get_service(service_id: ServiceId) -> ServiceDefinition:
    """FN-CAT-02."""
    try:
        return _CATALOGUE.services[service_id]
    except (KeyError, TypeError) as e:
        raise UnknownService from e


# Personal-account addresses (D-094): these reuse the personal session at login.live.com; the work/school
# addresses would ask again. A commit on any of these hosts tells the app the account is personal.
PERSONAL_START_URLS = {
    ServiceId.TEAMS: "https://teams.live.com/v2/",
    ServiceId.OUTLOOK: "https://outlook.live.com/mail/",
}
PERSONAL_HOSTS = frozenset({"teams.live.com", "outlook.live.com"})


# Ad networks seen in personal Outlook.com (D-095) and common ones; blocked in every frame.
AD_HOST_SUFFIXES = ("adnxs.com", "adsdkprod.azureedge.net", "doubleclick.net", "googlesyndication.com",
                    "adsrvr.org", "amazon-adsystem.com", "criteo.com", "taboola.com", "outbrain.com",
                    # Microsoft telemetry seen from Teams/Outlook (D-102, --trace request counts); functional
                    # hosts (skype.com, augloop, editor, delve) are deliberately not listed.
                    "events.data.microsoft.com", "pipe.aria.microsoft.com",
                    # Office's network-speed probe (2026-12-22): no use to the apps, and a one-off failed certificate
                    # check on it showed a message.
                    "fp.measure.office.com")  # fmt: skip


@lru_cache(maxsize=4096)  # runs on the GUI thread for every request; Office pages make hundreds per load
def is_ad_hostname(host: str) -> bool:
    return any(host == s or host.endswith("." + s) for s in AD_HOST_SUFFIXES)


def is_ad_host(url: NormalizedUrl) -> bool:
    return is_ad_hostname(url.host)


# Teams links opened from other apps (D-101): meetings, chats, channels ("/l/…"), personal meetings ("/meet/…").
MEETING_HOSTS = frozenset({"teams.microsoft.com", "teams.cloud.microsoft", "teams.live.com"})
MAX_LINK = 2048


def meeting_link(raw: str) -> NormalizedUrl | None:
    """A Teams link handed to the app from outside, or None. ``msteams:`` links become https on Teams."""
    if not isinstance(raw, str) or len(raw) > MAX_LINK:
        return None
    if raw.startswith("msteams:"):
        rest = raw[len("msteams:") :]
        rest = rest.removeprefix("//teams.microsoft.com")
        if not rest.startswith("/"):
            return None
        raw = "https://teams.microsoft.com" + rest
    try:
        u = parse_url(raw)
    except Exception:
        return None
    if u.scheme != "https" or not is_secure_default(u) or u.host not in MEETING_HOSTS or suspicious_path(u.path):
        return None
    return u if u.path.startswith(("/l/", "/meet/")) else None


def start_url(service_id: ServiceId, org: OrgHosts | None, personal: bool = False) -> str | None:
    """Start address of a service; None for org-gated services without confirmed org hosts."""
    if personal and service_id in PERSONAL_START_URLS:
        return PERSONAL_START_URLS[service_id]
    url = get_service(service_id).start_url
    if ORG_SITE_PLACEHOLDER in url or ORG_MY_PLACEHOLDER in url:
        if org is None:
            return None
        return url.replace(ORG_SITE_PLACEHOLDER, org.site_host).replace(ORG_MY_PLACEHOLDER, org.my_host)
    return url


def _is_ascii_lower_host(h: str) -> bool:
    return bool(h) and h.isascii() and h == h.lower() and "*" not in h and " " not in h


def validate_catalogue(cat: Catalogue) -> list[str]:
    """FN-CAT-03."""
    errors: list[str] = []
    if set(cat.services) != set(ServiceId):
        errors.append("catalogue must define exactly the 7 services")
    for sid, svc in cat.services.items():
        if svc.id is not sid:
            errors.append(f"{sid.value}: id mismatch")
        for h in svc.hosts | svc.subframe_hosts:
            if not _is_ascii_lower_host(h):
                errors.append(f"{sid.value}: invalid host {h!r}")
        if svc.needs_org:
            if ORG_SITE_PLACEHOLDER not in svc.start_url and ORG_MY_PLACEHOLDER not in svc.start_url:
                errors.append(f"{sid.value}: org-gated service needs an org start template")
        else:
            try:
                u = parse_url(svc.start_url)
                if not is_secure_default(u) or u.host not in svc.hosts:
                    errors.append(f"{sid.value}: start URL not secure-default on own hosts")
            except Exception:
                errors.append(f"{sid.value}: start URL invalid")
        for o in svc.permission_origins:
            if not is_secure_default(o) or o.host not in svc.hosts:
                errors.append(f"{sid.value}: permission origin {o} not secure-default on own hosts")
    for s in cat.suffixes:
        if not s.suffix.startswith(".") or not s.justification or s.scope != "subframe":
            errors.append(f"suffix {s.suffix!r}: needs leading dot, justification and scope=subframe")
        for d in cat.suffix_denylist:
            if s.suffix == d or (s.suffix.endswith(d) and _suffix_is_public_level(s.suffix, d)):
                errors.append(f"suffix {s.suffix!r} is on or under deny-listed {d!r}")
    si = cat.signin
    if not si.first_party_client_ids:
        errors.append("first-party client id list is empty")
    for sid in ServiceId:
        extra = _CLIENTS_BY_SERVICE.get(sid, frozenset()) - si.first_party_client_ids
        if sid not in _CLIENTS_BY_SERVICE or extra:
            errors.append(f"{sid.value}: per-service client ids missing or not first-party")
    for p in (*si.paths, *si.authorize_paths):
        if not p.startswith("/"):
            errors.append(f"sign-in path {p!r} must start with '/'")
    for host, bpath in cat.browser_only:
        if host in si.hosts:
            for p in si.paths:
                if _patterns_overlap(p, bpath):
                    errors.append(f"browser-only {bpath!r} overlaps sign-in path {p!r}")
    for seg in si.consent_path_segments:
        for p in si.paths:
            if seg in path_segments(p):
                errors.append(f"consent segment {seg!r} inside sign-in path {p!r}")
    for ap in si.authorize_paths:
        if ap not in si.paths:
            errors.append(f"authorize path {ap!r} not in sign-in paths")
    for ph in ("{to}", "{cc}", "{bcc}", "{subject}", "{body}"):
        if ph not in cat.compose_template:
            errors.append(f"compose template lacks {ph}")
    try:
        ct = parse_url(cat.compose_template.split("?", 1)[0])
        if not is_secure_default(ct) or ct.host not in cat.services[ServiceId.OUTLOOK].hosts:
            errors.append("compose template not on a secure Outlook host")
    except Exception:
        errors.append("compose template invalid")
    try:
        so = parse_url(si.sign_out_url)
        if not (is_secure_default(so) and so.host in si.hosts and _on_paths(so, si.paths)):
            errors.append("sign-out URL not on a sign-in path")
    except Exception:
        errors.append("sign-out URL invalid")
    return errors


# Deny-listed levels whose whole subtree is multi-tenant (a reviewed suffix may not sit under them).
_MULTI_TENANT = frozenset(d for d in _SUFFIX_DENYLIST if d.count(".") >= 2)


def _suffix_is_public_level(suffix: str, deny: str) -> bool:
    """``.cdn.office.net`` under the public ``.net`` is fine; ``.x.sharepoint.com`` under multi-tenant is not."""
    return suffix.endswith(deny) and deny in _MULTI_TENANT


def _on_paths(url: NormalizedUrl, patterns: tuple[str, ...]) -> bool:
    segs = path_segments(url.path)
    return any(_segments_match(segs, p) for p in patterns)


def service_for_url(url: NormalizedUrl, org: OrgHosts | None) -> ServiceId | None:
    """FN-CAT-04: owning service of a top-level page (exact hosts; suffixes never used)."""
    if not is_secure_default(url):
        return None
    for sid, svc in _CATALOGUE.services.items():
        if url.host in svc.hosts:
            return sid
    if org is not None:
        if url.host == org.site_host:
            return ServiceId.SHAREPOINT
        if url.host == org.my_host:
            return ServiceId.ONEDRIVE
    return None


def service_hosts(service: ServiceId, org: OrgHosts | None) -> frozenset[str]:
    """Catalogue hosts of a service plus its org host when confirmed."""
    hosts = set(get_service(service).hosts)
    if org is not None:
        if service is ServiceId.SHAREPOINT:
            hosts.add(org.site_host)
        elif service is ServiceId.ONEDRIVE:
            hosts.add(org.my_host)
    return frozenset(hosts)


# Microsoft pages that a running sign-in may need besides the sign-in hosts (D-100): MFA set-up
# ("more information required"), password reset, personal-account verification, seamless SSO, device sign-in.
SIGNIN_HELPER_HOSTS = frozenset({
    "mysignins.microsoft.com", "aka.ms", "account.activedirectory.windowsazure.com",
    "passwordreset.microsoftonline.com", "account.live.com", "autologon.microsoftazuread-sso.com",
    "device.login.microsoftonline.com",
})  # fmt: skip


def is_signin_helper(url: NormalizedUrl) -> bool:
    return is_secure_default(url) and url.host in SIGNIN_HELPER_HOSTS


SIGNIN_HOSTS = _SIGNIN.hosts


def is_sign_in_host(url: NormalizedUrl) -> bool:
    return is_secure_default(url) and url.host in _SIGNIN.hosts


_SUSPICIOUS_ESCAPES = ("%2f", "%5c", "%2e", "%00")


def suspicious_path(path: str) -> bool:
    """Encoded separators/dots or dot-segments: a server may normalise them differently from us."""
    low = path.lower()
    if any(e in low for e in _SUSPICIOUS_ESCAPES):
        return True
    return any(seg in (".", "..") or "/" in seg or "\\" in seg for seg in path_segments(path)) or any(
        raw in (".", "..") for raw in path.split("/")
    )


def is_sign_in_path(url: NormalizedUrl) -> bool:
    """FN-CAT-05. Fail closed on suspicious encodings."""
    return is_sign_in_host(url) and not suspicious_path(url.path) and _on_paths(url, _SIGNIN.paths)


def is_authorize_path(url: NormalizedUrl) -> bool:
    return is_sign_in_host(url) and not suspicious_path(url.path) and _on_paths(url, _SIGNIN.authorize_paths)


def is_consent_request(url: NormalizedUrl) -> bool:
    """FN-CAT-06."""
    if url.host not in _SIGNIN.hosts:
        return False
    if any(seg in _SIGNIN.consent_path_segments for seg in path_segments(url.path)):
        return True
    for name, value in query_params(url.query):
        if name == "prompt" and any(t.casefold() in _SIGNIN.consent_prompt_tokens for t in value.split()):
            return True
    return False


def compose_template() -> str:
    """FN-CAT-07."""
    return _CATALOGUE.compose_template


def sign_out_url() -> str:
    """FN-CAT-08."""
    return _SIGNIN.sign_out_url


def is_sign_out_url(url: NormalizedUrl) -> bool:
    so = parse_url(_SIGNIN.sign_out_url)
    return (
        url.scheme == so.scheme
        and url.host == so.host
        and url.port == so.port
        and (path_segments(url.path) == path_segments(so.path))
    )


def is_browser_only(url: NormalizedUrl) -> bool:
    """FN-CAT-09."""
    segs = path_segments(url.path)
    return any(url.host == h and _segments_match(segs, p) for h, p in _CATALOGUE.browser_only)


def is_allowed_subframe(url: NormalizedUrl, service: ServiceId) -> bool:
    """FN-CAT-10: exact subframe host or reviewed suffix on a label boundary."""
    if not is_secure_default(url):
        return False
    if url.host in get_service(service).subframe_hosts:
        return True
    return any(url.host.endswith(s.suffix) and len(url.host) > len(s.suffix) for s in _CATALOGUE.suffixes)


# Sign-in paths that can act on a session without a client-id check (SAML/WS-Fed/logout):
# reachable only from app- or popup-started flows or an existing sign-in session.
_RESTRICTED_SIGNIN_SEGMENTS = frozenset({"saml2", "wsfed", "logout", "uxlogout",
                                         "login.srf", "post.srf", "ppsecure", "logout.srf"})  # MSA (D-092)  # fmt: skip
# Parameters that send the browser somewhere after sign-in/out (ru, redirect_uri: personal accounts, D-092).
_RETURN_PARAMS = frozenset({"post_logout_redirect_uri", "wreply", "ru", "redirect_uri"})


def is_restricted_signin_path(url: NormalizedUrl) -> bool:
    return is_sign_in_host(url) and any(seg in _RESTRICTED_SIGNIN_SEGMENTS for seg in path_segments(url.path))


# shortcut: work/school sign-out only; add personal accounts (login.live.com) once a trace shows their address.
_LOGOUT_SEGMENTS = frozenset({"logout", "uxlogout"})


def is_logout_path(url: NormalizedUrl) -> bool:
    """Microsoft's work/school sign-out endpoints (oauth2 logout, uxlogout)."""
    return is_sign_in_host(url) and any(seg in _LOGOUT_SEGMENTS for seg in path_segments(url.path))


def return_targets_ok(url: NormalizedUrl, extra: frozenset[str] = frozenset()) -> bool:
    """Every post-logout / WS-Fed return address must be a secure catalogue service or sign-in host
    (or one of ``extra``: the launcher, for the organisation lookup)."""
    for name, value in query_params(url.query):
        if name not in _RETURN_PARAMS:
            continue
        try:
            target = parse_url(value)
        except Exception:
            return False
        if not is_secure_default(target):
            return False
        if service_for_url(target, None) is None and target.host not in _SIGNIN.hosts | extra:
            return False
    return True


def is_first_party_signin(url: NormalizedUrl, service: ServiceId | None = None) -> bool:
    """FN-CAT-11: authorize requests only for catalogue-listed first-party client IDs.

    Fail closed: any path with an ``authorize`` segment (wherever it sits) needs the client-id check.
    With ``service`` given, the client ID must also belong to that service (security review item 4).
    A silent sign-in for an app embedded in a service, brokered by that service, counts as the service's own.
    """
    if suspicious_path(url.path):
        return False
    if not (_on_paths(url, _SIGNIN.authorize_paths) or any("authorize" in seg for seg in path_segments(url.path))):
        return True
    params = query_params(url.query)
    ids = [v for n, v in params if n == "client_id"]
    if len(ids) != 1:
        return False
    cid = ids[0].strip().casefold()
    allowed = _SIGNIN.first_party_client_ids if service is None else _CLIENTS_BY_SERVICE[service]
    return cid in allowed or _brokered_silently(params, allowed, service)


def _brokered_silently(params: list[tuple[str, str]], allowed: frozenset[str], service: ServiceId | None) -> bool:
    """Teams renews the tokens of the apps embedded in it (nested app authentication) with their client ids,
    brokered by its own: a ``brk-…://`` redirect makes Microsoft answer at the broker's address, and
    ``prompt=none`` shows no page, so no consent or sign-in screen of the embedded app can appear.
    Blocked, Teams stalled after a day without the app until a reload or a new sign-in (2026-12-09)."""

    def one(name: str) -> str | None:
        values = [v for n, v in params if n == name]
        return values[0] if len(values) == 1 else None

    broker, back = one("brk_client_id"), one("brk_redirect_uri")
    if one("prompt") != "none" or not (one("redirect_uri") or "").startswith("brk-"):
        return False
    if broker is None or back is None or broker.strip().casefold() not in allowed:
        return False
    try:
        owner = service_for_url(parse_url(back), None)
    except Exception:
        return False
    return owner is not None and (service is None or owner is service)


def permission_origins(service: ServiceId) -> frozenset[Origin]:
    """FN-CAT-12."""
    return get_service(service).permission_origins


def service_for_origin(origin: Origin) -> ServiceId | None:
    for sid, svc in _CATALOGUE.services.items():
        if origin in svc.permission_origins:
            return sid
    return None
