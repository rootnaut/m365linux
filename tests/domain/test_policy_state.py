"""MOD-PERM, MOD-SIGNIN, MOD-WS, MOD-TENANT."""

import pytest

from m365linux.domain import perm, signin, workspace
from m365linux.domain.tenant import derive_org_hosts, own_org_host, validate_org_hosts
from m365linux.domain.types import (
    AuditType,
    CommitObservation,
    LoadResult,
    NotOrganisationRedirect,
    Origin,
    PageKind,
    PermDecisionKind,
    PermissionRequest,
    PermissionType,
    RememberedPermissions,
    ServiceId,
    SignInState,
    UnknownService,
    WsActionKind,
)
from m365linux.domain.url import parse_url

T = Origin("https", "teams.microsoft.com", 443)
O = Origin("https", "outlook.office.com", 443)
P = PermissionType
NONE = RememberedPermissions()


def req(o, p, hidden=False):
    return PermissionRequest(o, p, hidden)


class TestPermissions:
    @pytest.mark.parametrize(
        "origin,ptype,expected",
        [
            (T, P.MIC, PermDecisionKind.ASK),
            (T, P.CAMERA, PermDecisionKind.ASK),
            (T, P.SCREEN, PermDecisionKind.ASK),
            (T, P.NOTIFICATIONS, PermDecisionKind.GRANT),
            (O, P.NOTIFICATIONS, PermDecisionKind.GRANT),
            (O, P.MIC, PermDecisionKind.DENY),
            (T, P.CLIPBOARD_RW, PermDecisionKind.DENY),
            (T, P.IDLE, PermDecisionKind.DENY),
            (T, P.GEOLOCATION, PermDecisionKind.DENY),
            (T, P.OTHER, PermDecisionKind.DENY),
            (Origin("https", "x.teams.microsoft.com", 443), P.MIC, PermDecisionKind.DENY),
            (Origin("http", "teams.microsoft.com", 80), P.MIC, PermDecisionKind.DENY),
            (Origin("https", "teams.microsoft.com", 8443), P.MIC, PermDecisionKind.DENY),
            (Origin("https", "evil.com", 443), P.NOTIFICATIONS, PermDecisionKind.DENY),
        ],
    )
    def test_table(self, origin, ptype, expected):
        assert perm.decide_permission(req(origin, ptype), NONE).kind is expected

    def test_may_remember(self):
        assert perm.decide_permission(req(T, P.MIC), NONE).may_remember
        assert not perm.decide_permission(req(T, P.SCREEN), NONE).may_remember

    def test_remembered(self):
        r = RememberedPermissions(frozenset({(T, P.MIC, True), (T, P.CAMERA, False)}))
        assert perm.decide_permission(req(T, P.MIC), r).kind is PermDecisionKind.GRANT
        assert perm.decide_permission(req(T, P.CAMERA), r).kind is PermDecisionKind.DENY

    def test_hidden_page(self):  # D-068 B4
        r = RememberedPermissions(frozenset({(T, P.MIC, True)}))
        assert perm.decide_permission(req(T, P.MIC, hidden=True), r).kind is PermDecisionKind.GRANT
        assert perm.decide_permission(req(T, P.CAMERA, hidden=True), r).kind is PermDecisionKind.DENY
        assert perm.decide_permission(req(T, P.SCREEN, hidden=True), r).kind is PermDecisionKind.DENY
        assert perm.decide_permission(req(T, P.NOTIFICATIONS, hidden=True), r).kind is PermDecisionKind.GRANT

    def test_session_denials(self):  # D-068 B4
        d = perm.record_session_denial({}, req(T, P.SCREEN))
        assert perm.decide_permission(req(T, P.SCREEN), NONE, d).kind is PermDecisionKind.ASK
        d = perm.record_session_denial(d, req(T, P.SCREEN))
        assert perm.decide_permission(req(T, P.SCREEN), NONE, d).kind is PermDecisionKind.DENY

    def test_audit_has_detail(self):
        r = perm.decide_permission(req(T, P.NOTIFICATIONS), NONE)
        assert r.audit[0].etype is AuditType.PERM_GRANTED and r.audit[0].detail is P.NOTIFICATIONS

    def test_errors_deny(self):
        assert perm.decide_permission(req(T, P.MIC), None).kind is PermDecisionKind.DENY  # type: ignore[arg-type]

    def test_record_answer(self):
        r, audit = perm.record_answer(req(T, P.MIC), True, True, NONE)
        assert (T, P.MIC, True) in r.entries and audit[0].etype is AuditType.PERM_GRANTED
        r2, _ = perm.record_answer(req(T, P.MIC), False, True, r)
        assert r2.entries == frozenset({(T, P.MIC, False)})
        r3, audit3 = perm.record_answer(req(T, P.SCREEN), True, True, NONE)
        assert r3 == NONE and audit3
        r4, _ = perm.record_answer(req(T, P.MIC), True, False, NONE)
        assert r4 == NONE
        r5, _ = perm.record_answer(req(O, P.MIC), True, True, NONE)
        assert r5 == NONE

    def test_revoke(self):
        r = RememberedPermissions(frozenset({(T, P.MIC, True)}))
        r2, audit = perm.revoke(T, P.MIC, r)
        assert r2 == NONE and audit[0].etype is AuditType.PERM_REVOKED
        assert perm.revoke(T, P.MIC, NONE) == (NONE, ())

    def test_validate_remembered(self):
        raw = [
            ("https://teams.microsoft.com", "mic", True),
            ("https://teams.microsoft.com:443", "camera", False),
            ("https://teams.microsoft.com", "clipboard_rw", True),
            ("https://evil.com", "mic", True),
            ("https://outlook.office.com", "mic", True),
            ("not a url", "mic", True),
            ("https://teams.microsoft.com", "mic", "yes"),
            ("https://teams.microsoft.com", "laser", True),
            ("short",),
            42,
        ]
        r = perm.validate_remembered(raw)
        assert r.entries == frozenset({(T, P.MIC, True), (T, P.CAMERA, False)})
        assert perm.validate_remembered(None) == NONE  # type: ignore[arg-type]

    def test_serialise_round_trip(self):
        r = RememberedPermissions(frozenset({(T, P.MIC, True)}))
        assert perm.validate_remembered(perm.serialise_remembered(r)) == r


def obs(url, kind=PageKind.SERVICE, service=ServiceId.TEAMS, app=False, signin_path=None):
    u = parse_url(url)
    on = signin_path if signin_path is not None else u.host == "login.microsoftonline.com"
    return CommitObservation(service, kind, u, on, app)


class TestSignIn:
    AUTH = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"

    def test_initial(self):
        assert signin.initial_signin_state() is SignInState.UNKNOWN

    def test_first_sign_in(self):
        s, a = signin.observe_commit(SignInState.UNKNOWN, obs(self.AUTH, app=True))
        assert s is SignInState.SIGNING_IN and a[0].etype is AuditType.SIGNIN_STATE
        s, _ = signin.observe_commit(s, obs(self.AUTH))
        assert s is SignInState.SIGNING_IN
        s, _ = signin.observe_commit(s, obs("https://teams.microsoft.com/v2/"))
        assert s is SignInState.SIGNED_IN

    def test_expiry(self):
        s, _ = signin.observe_commit(SignInState.SIGNED_IN, obs(self.AUTH))
        assert s is SignInState.EXPIRED

    def test_app_started_signin_page_is_not_expiry(self):
        s, a = signin.observe_commit(SignInState.SIGNED_IN, obs(self.AUTH, app=True))
        assert s is SignInState.SIGNED_IN and a == ()

    def test_popup_only_moves_forward(self):
        s, _ = signin.observe_commit(SignInState.SIGNED_IN, obs(self.AUTH, kind=PageKind.POPUP))
        assert s is SignInState.SIGNED_IN
        s, _ = signin.observe_commit(SignInState.SIGNED_OUT, obs(self.AUTH, kind=PageKind.POPUP))
        assert s is SignInState.SIGNING_IN

    def test_other_page_kinds_ignored(self):
        assert signin.observe_commit(SignInState.UNKNOWN, obs(self.AUTH, kind=PageKind.BLANK_CHECK)) == (
            SignInState.UNKNOWN, ())  # fmt: skip

    def test_signed_out(self):
        s, a = signin.on_signed_out(SignInState.SIGNED_IN)
        assert s is SignInState.SIGNED_OUT and a[0].etype is AuditType.SIGNOUT


ALL = frozenset(ServiceId)
K = WsActionKind


def kinds(actions):
    return [(a.kind, a.service) for a in actions]


class TestWorkspace:
    def test_initial_gating(self):
        ws = workspace.initial_workspace(ALL, 600, False)
        assert not ws.slots[ServiceId.ONEDRIVE].enabled and ws.slots[ServiceId.TEAMS].enabled
        assert workspace.initial_workspace(ALL, 600, True).slots[ServiceId.SHAREPOINT].enabled

    @pytest.mark.parametrize("d", [59, 3601, True, 600.0])
    def test_delay_bounds(self, d):
        with pytest.raises(ValueError):
            workspace.initial_workspace(ALL, d, False)

    def test_select(self):
        ws = workspace.initial_workspace(ALL, 600, False)
        ws, a = workspace.select_service(ws, ServiceId.TEAMS, 0)
        assert kinds(a) == [(K.LOAD, ServiceId.TEAMS), (K.SHOW, ServiceId.TEAMS)]
        ws, a = workspace.select_service(ws, ServiceId.TEAMS, 1)
        assert kinds(a) == [(K.SHOW, ServiceId.TEAMS)]
        ws, a = workspace.select_service(ws, ServiceId.ONEDRIVE, 2)
        assert kinds(a) == [(K.OFFER_ORG, ServiceId.ONEDRIVE)] and ws.active is ServiceId.TEAMS
        with pytest.raises(UnknownService):
            workspace.select_service(ws, "teams", 0)  # type: ignore[arg-type]

    def test_suspend_and_resume(self):
        ws = workspace.initial_workspace(ALL, 60, False)
        ws, _ = workspace.select_service(ws, ServiceId.WORD, 0)
        ws, _ = workspace.select_service(ws, ServiceId.TEAMS, 10)
        ws, _ = workspace.select_service(ws, ServiceId.OUTLOOK, 20)
        ws, a = workspace.tick(ws, 69)
        assert a == ()
        ws, a = workspace.tick(ws, 70)
        assert kinds(a) == [(K.SUSPEND, ServiceId.WORD), (K.CLOSE_POPUPS, ServiceId.WORD)]
        _, a = workspace.tick(ws, 10_000)
        assert a == ()  # Teams never suspended, Outlook active, Word already discarded
        ws, a = workspace.select_service(ws, ServiceId.WORD, 100)
        assert kinds(a) == [(K.RESUME, ServiceId.WORD), (K.SHOW, ServiceId.WORD)]

    def test_hidden_service_not_selectable(self):
        ws = workspace.initial_workspace(frozenset({ServiceId.TEAMS}), 600, False)
        assert workspace.select_service(ws, ServiceId.WORD, 0)[1] == ()

    def test_observe_load(self):
        ws = workspace.initial_workspace(ALL, 600, False)
        ws, a = workspace.observe_load(ws, ServiceId.TEAMS, LoadResult.NETWORK_ERROR)
        assert ws.slots[ServiceId.TEAMS].offline and kinds(a) == [(K.SHOW_OFFLINE, ServiceId.TEAMS)]
        ws, a = workspace.observe_load(ws, ServiceId.TEAMS, LoadResult.OK)
        assert not ws.slots[ServiceId.TEAMS].offline and a == ()

    def test_org_toggle(self):
        ws = workspace.initial_workspace(ALL, 600, True)
        ws, _ = workspace.select_service(ws, ServiceId.SHAREPOINT, 0)
        ws, a = workspace.set_org_confirmed(ws, False)
        assert (K.UNLOAD, ServiceId.SHAREPOINT) in kinds(a) and (K.SHOW, ServiceId.TEAMS) in kinds(a)
        assert not ws.slots[ServiceId.SHAREPOINT].enabled and ws.active is ServiceId.TEAMS
        ws, a = workspace.set_org_confirmed(ws, True)
        assert ws.slots[ServiceId.SHAREPOINT].enabled and ws.org_confirmed

    def test_apply_settings(self):
        ws = workspace.initial_workspace(ALL, 600, False)
        ws, _ = workspace.select_service(ws, ServiceId.WORD, 0)
        ws, a = workspace.apply_settings(ws, ALL - {ServiceId.WORD}, 300, now=1.0)
        assert (K.UNLOAD, ServiceId.WORD) in kinds(a) and ws.active is ServiceId.TEAMS
        assert ws.suspend_delay_s == 300
        with pytest.raises(ValueError):
            workspace.apply_settings(ws, ALL, 5, now=1.0)

    def test_apply_settings_hide_all(self):
        ws = workspace.initial_workspace(ALL, 600, False)
        ws, _ = workspace.select_service(ws, ServiceId.TEAMS, 0)
        ws, _ = workspace.apply_settings(ws, frozenset(), 600, now=1.0)
        assert ws.active is None

    def test_validate_settings(self):
        s, bad = workspace.validate_settings({})
        assert s.suspend_delay_s == 600 and bad == ()
        s, bad = workspace.validate_settings({"visible": ["teams", "evil"], "suspend_delay_s": 5,
                                              "notifications": "yes", "update_opt_in": 1, "autostart": True})  # fmt: skip
        assert s.visible == frozenset({ServiceId.TEAMS}) and s.suspend_delay_s == 60 and s.autostart
        assert set(bad) == {"visible", "suspend_delay_s", "notifications", "update_opt_in"}
        assert workspace.validate_settings("x")[1] == ("all",)
        s, bad = workspace.validate_settings({"visible": 3, "suspend_delay_s": True, "update_opt_in": None})
        assert set(bad) == {"visible", "suspend_delay_s"} and s.update_opt_in is None

    def test_settings_round_trip(self):
        s, _ = workspace.validate_settings({"visible": ["teams", "word"], "update_opt_in": False})
        assert workspace.validate_settings(workspace.settings_to_raw(s)) == (s, ())


class TestTenant:
    def test_valid(self):
        o = derive_org_hosts(parse_url("https://contoso-my.sharepoint.com/personal/x"))
        assert (o.site_host, o.my_host) == ("contoso.sharepoint.com", "contoso-my.sharepoint.com")

    @pytest.mark.parametrize("raw", ["https://contoso.sharepoint.com/", "https://a.b-my.sharepoint.com/",
                                     "http://contoso-my.sharepoint.com/", "https://contoso-my.sharepoint.com:8443/",
                                     "https://evil-my.sharepoint.com.attacker.com/"])  # fmt: skip
    def test_invalid(self, raw):
        with pytest.raises(NotOrganisationRedirect):
            derive_org_hosts(parse_url(raw))

    def test_empty_label(self):
        from m365linux.domain.types import NormalizedUrl

        with pytest.raises(NotOrganisationRedirect):
            derive_org_hosts(NormalizedUrl("https", "-my.sharepoint.com", 443, "/"))

    def test_validate(self):
        assert validate_org_hosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")
        assert validate_org_hosts("evil.sharepoint.com", "contoso-my.sharepoint.com") is None
        assert validate_org_hosts("*.sharepoint.com", "*-my.sharepoint.com") is None
        assert validate_org_hosts(None, 3) is None

    def test_own_addresses(self):  # an organisation's own SharePoint addresses (FN-TEN-03)
        assert own_org_host(parse_url("https://mydocs.contoso.com/personal/x")) == "mydocs.contoso.com"
        for raw in (
            "https://contoso.sharepoint.com/",
            "https://x.office.com/",
            "https://www.office.com/",
            "https://login.microsoftonline.com/",
            "https://teams.microsoft.com/",
            "https://10.0.0.1/",
            "https://intranet/",
            "http://mydocs.contoso.com/",
            "https://mydocs.contoso.com:8443/",
            "https://x.azurewebsites.net/",
            "https://res.cdn.office.net/",
        ):
            assert own_org_host(parse_url(raw)) is None, raw
        assert validate_org_hosts("sites.contoso.com", "mydocs.contoso.com")
        assert validate_org_hosts("mydocs.contoso.com", "mydocs.contoso.com") is None
        assert validate_org_hosts("sites.contoso.com", "x.sharepoint.com") is None
        assert validate_org_hosts("www.office.com", "mydocs.contoso.com") is None

    def test_repr_hides_org(self):
        assert "contoso" not in repr(derive_org_hosts(parse_url("https://contoso-my.sharepoint.com/")))
