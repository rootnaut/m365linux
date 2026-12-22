from dataclasses import replace

import pytest

from m365linux.domain import catalogue as cat
from m365linux.domain.types import InvalidUrl, OrgHosts, Origin, ServiceId, SuffixEntry, UnknownService
from m365linux.domain.url import parse_url

ORG = OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")
FP = "5e3ce6c0-2b1f-4285-8d4b-75ee78787346"
AUTH = f"https://login.microsoftonline.com/common/oauth2/v2.0/authorize?client_id={FP}"


def test_singleton_and_immutable():
    c = cat.get_catalogue()
    assert c is cat.get_catalogue() and len(c.services) == 7
    with pytest.raises(TypeError):
        c.services[ServiceId.TEAMS] = None  # type: ignore[index]


def test_current_catalogue_is_valid():
    assert cat.validate_catalogue(cat.get_catalogue()) == []


def test_get_service():
    assert cat.get_service(ServiceId.TEAMS).may_suspend is False
    assert cat.get_service(ServiceId.OUTLOOK).may_suspend is False
    assert cat.get_service(ServiceId.ONEDRIVE).needs_org and cat.get_service(ServiceId.SHAREPOINT).needs_org
    with pytest.raises(UnknownService):
        cat.get_service("teams")  # type: ignore[arg-type]


def test_start_url():
    assert cat.start_url(ServiceId.SHAREPOINT, None) is None
    assert cat.start_url(ServiceId.SHAREPOINT, ORG) == "https://contoso.sharepoint.com/"
    assert cat.start_url(ServiceId.ONEDRIVE, ORG) == "https://contoso-my.sharepoint.com/"
    assert cat.start_url(ServiceId.TEAMS, None).startswith("https://teams.microsoft.com")


class TestValidate:
    def _bad(self, **kw):
        return cat.validate_catalogue(replace(cat.get_catalogue(), **kw))

    def test_wildcard_host(self):
        svc = replace(cat.get_service(ServiceId.WORD), hosts=frozenset({"*.cloud.microsoft"}))
        services = dict(cat.get_catalogue().services)
        services[ServiceId.WORD] = svc
        assert self._bad(services=services)

    def test_http_start_url(self):
        svc = replace(cat.get_service(ServiceId.WORD), start_url="http://word.cloud.microsoft/")
        services = dict(cat.get_catalogue().services)
        services[ServiceId.WORD] = svc
        assert self._bad(services=services)

    def test_permission_origin_foreign(self):
        svc = replace(
            cat.get_service(ServiceId.TEAMS), permission_origins=frozenset({Origin("https", "evil.com", 443)})
        )
        services = dict(cat.get_catalogue().services)
        services[ServiceId.TEAMS] = svc
        assert self._bad(services=services)

    def test_missing_service(self):
        services = dict(cat.get_catalogue().services)
        del services[ServiceId.WORD]
        assert self._bad(services=services)

    def test_suffix_sharepoint(self):
        assert self._bad(suffixes=(SuffixEntry(".sharepoint.com", "x"),))

    def test_suffix_under_multitenant(self):
        assert self._bad(suffixes=(SuffixEntry(".contoso.sharepoint.com", "x"),))

    def test_suffix_scope(self):
        assert self._bad(suffixes=(SuffixEntry(".cdn.office.net", "x", scope="top"),))

    def test_suffix_no_justification(self):
        assert self._bad(suffixes=(SuffixEntry(".cdn.office.net", ""),))

    def test_overlap_device_login(self):
        bo = (*cat.get_catalogue().browser_only, ("login.microsoftonline.com", "/common/oauth2/v2.0/authorize/x"))
        assert self._bad(browser_only=bo)

    def test_empty_client_ids(self):
        si = replace(cat.get_catalogue().signin, first_party_client_ids=frozenset())
        assert self._bad(signin=si)

    def test_sign_out_not_on_path(self):
        si = replace(cat.get_catalogue().signin, sign_out_url="https://login.microsoftonline.com/elsewhere")
        assert self._bad(signin=si)

    def test_template_placeholder(self):
        assert self._bad(compose_template="https://outlook.office.com/mail/deeplink/compose?to={to}")

    def test_template_foreign_host(self):
        t = "https://evil.com/c?to={to}&cc={cc}&bcc={bcc}&subject={subject}&body={body}"
        assert self._bad(compose_template=t)


class TestServiceForUrl:
    def test_teams(self):
        assert cat.service_for_url(parse_url("https://teams.microsoft.com/x"), None) is ServiceId.TEAMS

    def test_cloud_microsoft(self):
        assert cat.service_for_url(parse_url("https://outlook.cloud.microsoft/mail/"), None) is ServiceId.OUTLOOK
        assert cat.service_for_url(parse_url("https://word.cloud.microsoft/"), None) is ServiceId.WORD

    @pytest.mark.parametrize("raw", ["http://teams.microsoft.com/", "https://teams.microsoft.com:8443/",
                                     "https://contosoevil.sharepoint.com/", "https://x.cdn.office.net/",
                                     "https://evil-teams.microsoft.com/", "https://login.live.com/"])  # fmt: skip
    def test_none(self, raw):
        assert cat.service_for_url(parse_url(raw), ORG) is None

    def test_org(self):
        assert cat.service_for_url(parse_url("https://contoso.sharepoint.com/"), ORG) is ServiceId.SHAREPOINT
        assert cat.service_for_url(parse_url("https://contoso-my.sharepoint.com/"), ORG) is ServiceId.ONEDRIVE
        assert cat.service_for_url(parse_url("https://contoso.sharepoint.com/"), None) is None


class TestSignIn:
    def test_paths(self):
        assert cat.is_sign_in_path(parse_url(AUTH))
        assert cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/contoso.com/oauth2/v2.0/authorize"))
        assert cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/common/SAS/ProcessAuth"))

    def test_segment_boundary(self):
        assert not cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/common/oauth2evil"))
        assert not cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/common/oauth2/v2.0/authorizex"))

    def test_port_and_scheme(self):
        assert not cat.is_sign_in_path(parse_url("https://login.microsoftonline.com:444/common/login"))
        assert not cat.is_sign_in_path(parse_url("http://login.microsoftonline.com/common/login"))

    def test_sign_out_url_is_sign_in_path(self):
        u = parse_url(cat.sign_out_url())
        assert cat.is_sign_in_path(u) and cat.is_sign_out_url(u)


@pytest.mark.parametrize(
    "raw",
    [
        "https://login.microsoftonline.com/common/adminconsent?client_id=x",
        "https://login.microsoftonline.com/common/%61dminconsent",
        "https://login.microsoftonline.com/x/v2.0/adminconsent",
        "https://login.microsoftonline.com/ADMINCONSENT",
        f"{AUTH}&prompt=consent",
        f"{AUTH}&PROMPT=Consent",
        f"{AUTH}&prompt=select_account%20consent",
        f"{AUTH}&prompt=admin_consent",
        f"{AUTH}&prompt=login&prompt=consent",
    ],
)
def test_consent(raw):
    assert cat.is_consent_request(parse_url(raw))


def test_not_consent():
    assert not cat.is_consent_request(parse_url(f"{AUTH}&prompt=login"))
    assert not cat.is_consent_request(parse_url("https://teams.microsoft.com/adminconsent"))


def test_compose_template():
    t = cat.compose_template()
    u = parse_url(t.split("?")[0])
    assert u.host == "outlook.office.com" and u.port == 443
    for ph in ("{to}", "{cc}", "{bcc}", "{subject}", "{body}"):
        assert ph in t


def test_browser_only():
    assert cat.is_browser_only(parse_url("https://forms.office.com/r/abc"))
    assert cat.is_browser_only(parse_url("https://login.microsoftonline.com/common/oauth2/deviceauth"))
    assert cat.is_browser_only(parse_url("https://microsoft.com/devicelogin"))
    assert not cat.is_browser_only(parse_url(AUTH))


def test_subframe():
    assert cat.is_allowed_subframe(parse_url("https://statics.teams.cdn.office.net/x"), ServiceId.TEAMS)
    assert cat.is_allowed_subframe(parse_url("https://a.cdn.office.net/x"), ServiceId.WORD)
    assert not cat.is_allowed_subframe(parse_url("https://xcdn.office.net/x"), ServiceId.WORD)
    assert not cat.is_allowed_subframe(parse_url("https://cdn.office.net/x"), ServiceId.WORD)
    assert not cat.is_allowed_subframe(parse_url("http://statics.teams.cdn.office.net/x"), ServiceId.TEAMS)


class TestFirstParty:
    def test_known(self):
        assert cat.is_first_party_signin(parse_url(AUTH))

    def test_case_insensitive_name_and_value(self):
        assert cat.is_first_party_signin(parse_url(AUTH.replace("client_id", "CLIENT_ID").upper().replace(
            "HTTPS://LOGIN.MICROSOFTONLINE.COM", "https://login.microsoftonline.com")))  # fmt: skip

    def test_unknown(self):
        assert not cat.is_first_party_signin(parse_url(AUTH.replace(FP, "11111111-1111-1111-1111-111111111111")))

    def test_two_ids(self):
        assert not cat.is_first_party_signin(parse_url(AUTH + "&client_id=" + FP))

    def test_missing(self):
        assert not cat.is_first_party_signin(
            parse_url("https://login.microsoftonline.com/common/oauth2/v2.0/authorize")
        )

    def test_non_authorize(self):
        assert cat.is_first_party_signin(parse_url("https://login.microsoftonline.com/common/login"))


def test_permission_origins():
    o = cat.permission_origins(ServiceId.TEAMS)
    assert Origin("https", "teams.microsoft.com", 443) in o
    assert all(x.scheme == "https" and x.port == 443 for x in o)
    assert cat.permission_origins(ServiceId.WORD) == frozenset()
    assert cat.service_for_origin(Origin("https", "teams.microsoft.com", 443)) is ServiceId.TEAMS
    assert cat.service_for_origin(Origin("https", "evil.com", 443)) is None


def test_wildcard_and_fixed_names():
    u = parse_url("https://login.microsoftonline.com/savedusers/oauth2/v2.0/authorize?client_id=evil")
    assert cat.is_authorize_path(u) and not cat.is_first_party_signin(u)
    assert cat.is_authorize_path(parse_url("https://login.microsoftonline.com/contoso.com/oauth2/authorize"))


def test_fixed_names_match_exactly():  # automated security review finding
    u = parse_url("https://login.microsoftonline.com/savedusers/oauth2/v2.0/authorize?client_id=evil")
    assert not cat.is_first_party_signin(u)
    assert cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/savedusers"))
    assert not cat.is_sign_in_path(parse_url("https://login.microsoftonline.com/savedusers/x"))


def test_browser_only_wildcard_matches_any_segment():  # automated security review finding
    assert cat.is_browser_only(parse_url("https://login.microsoftonline.com/savedusers/oauth2/deviceauth"))


def test_authorize_anywhere_needs_first_party():
    u = parse_url("https://login.microsoftonline.com/common/x/oauth2/authorize?client_id=evil")
    assert not cat.is_first_party_signin(u)


@pytest.mark.parametrize("path", ["/common/oauth2%2Fv2.0%2Fauthorize", "/common/login/..%2Foauth2/v2.0/authorize",
                                  "/common/./oauth2/v2.0/authorize", "/common/oauth2/v2.0/%2E%2E/authorize",
                                  "/common/login%5C..%5Cx", "/common/xauthorizex"])  # fmt: skip
def test_suspicious_sign_in_paths_fail_closed(path):  # automated security review finding
    try:
        u = parse_url(f"https://login.microsoftonline.com{path}?client_id=evil")
    except InvalidUrl:
        return  # rejected even earlier (dot segments, security review item 4)
    assert not cat.is_first_party_signin(u)
    if "xauthorizex" not in path:
        assert not cat.is_sign_in_path(u)


class TestMeetingLinks:  # D-101
    @pytest.mark.parametrize("raw, host", [
        ("https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0?context=%7b%7d", "teams.microsoft.com"),
        ("msteams:/l/meetup-join/19%3ameeting_abc%40thread.v2/0", "teams.microsoft.com"),
        ("msteams://teams.microsoft.com/l/chat/0/0?users=a@b.c", "teams.microsoft.com"),
        ("https://teams.live.com/meet/9312345678?p=abc", "teams.live.com"),
    ])  # fmt: skip
    def test_accepted(self, raw, host):
        u = cat.meeting_link(raw)
        assert u is not None and u.host == host

    @pytest.mark.parametrize("raw", [
        "https://evil.example/l/meetup-join/x", "http://teams.microsoft.com/l/x", "https://teams.microsoft.com/v2/",
        "msteams:evil", "javascript:alert(1)", "https://teams.microsoft.com/l/../admin", "https://teams.microsoft.com:8443/l/x",
        "https://teams.microsoft.com/l/" + "a" * 3000, "",
    ])  # fmt: skip
    def test_rejected(self, raw):
        assert cat.meeting_link(raw) is None


def test_telemetry_blocked_but_teams_services_not():  # D-102
    for host in (
        "teams.events.data.microsoft.com",
        "eu-mobile.events.data.microsoft.com",
        "browser.pipe.aria.microsoft.com",
        "config.fp.measure.office.com",  # Office's network-speed probe
    ):
        assert cat.is_ad_hostname(host)
    for host in ("teams.live.com", "edge.skype.com", "go.trouter.teams.microsoft.com", "augloop.office.com",
                 "editor.svc.cloud.microsoft", "loki.delve.office.com", "data.microsoft.com",
                 "measure.office.com", "office.com"):  # fmt: skip
        assert not cat.is_ad_hostname(host)
