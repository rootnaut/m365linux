"""MOD-DLP, MOD-AUDEV, MOD-MSG, MOD-PATHS, shared type reprs."""

from datetime import UTC, datetime
from urllib.parse import quote

import pytest

from m365linux.domain import audev, dlp, msg
from m365linux.domain.paths import app_paths, wipe_list
from m365linux.domain.types import (
    AuditType,
    CommitEvent,
    DomainError,
    FrameKind,
    InvalidUrl,
    LinkDownload,
    MessageKey,
    NavDecision,
    NavDecisionKind,
    NavigationEvent,
    NavType,
    NewWindowEvent,
    OrgHosts,
    PermissionType,
    RedactedText,
    ServiceId,
    UnknownMessage,
    UnsafePath,
    WindowDecisionKind,
    WindowResult,
)
from m365linux.domain.url import parse_url, serialise


class TestDownloads:
    def test_admit(self):
        assert dlp.admit_download(ServiceId.TEAMS) and not dlp.admit_download(None)

    def test_link_download(self):  # FN-DLP-05 (ADR-0018): what the right-click Download does with a link
        own = OrgHosts("teamsite.contoso.com", "mydocs.contoso.com")
        file = "https://teamsite.contoso.com/:p:/s/Sales/EabcDEF?e=1"
        folder = "https://teamsite.contoso.com/:f:/s/Sales/EabcDEF"

        def run(raw, org=own):
            kind, url = dlp.link_download(parse_url(raw), org)
            return kind, serialise(url)

        assert run(file) == (LinkDownload.FILE, file + "&download=1")
        assert run(folder) == (LinkDownload.FOLDER, folder)
        assert run(file, None) == (LinkDownload.NEEDS_ORG, file)
        for other in ("https://example.com/report.pdf", "https://teamsite.contoso.com/sites/Sales/SitePages/Home.aspx"):
            assert run(other) == (LinkDownload.PLAIN, other)
        safe = "https://teams.public.onecdn.static.microsoft/evergreen-assets/safelinks/2/atp-safelinks.html?url="
        assert run(safe + quote(file, safe="") + "&locale=en-us") == (LinkDownload.FILE, file + "&download=1")
        assert dlp.HELPER_DOWNLOAD_TIMEOUT_S == 60.0

    @pytest.mark.parametrize(
        "raw,clean",
        [
            ("../../x.sh", "x.sh"),
            ("..\\..\\x.sh", "x.sh"),
            ("evil\u202egnp.sh", "evilgnp.sh"),
            ("a\u200eb.pdf", "ab.pdf"),
            ("a\x00b.pdf", "ab.pdf"),
            (".bashrc", "bashrc"),
            ("", "download"),
            ("..", "download"),
            ("/", "download"),
            (None, "download"),
            ("é.txt", "é.txt"),
        ],
    )
    def test_clean(self, raw, clean):
        assert dlp.clean_filename(raw) == clean

    def test_long_name_keeps_extension(self):
        out = dlp.clean_filename("é" * 300 + ".pdf")
        assert out.endswith(".pdf") and len(out.encode()) <= 200

    def test_long_name_without_extension(self):
        assert len(dlp.clean_filename("a" * 300).encode()) <= 200

    @pytest.mark.parametrize("name,bad", [("a.desktop", True), ("a.SH", True), ("a.AppImage", True), ("a.so", True),
                                          ("a.svg", True), ("x.pdf.sh", True), ("a.pdf", False), ("noext", False)])  # fmt: skip
    def test_dangerous(self, name, bad):
        assert dlp.is_dangerous(name) is bad

    def test_target_path(self):
        assert dlp.target_path("/home/u/Downloads", "a.pdf", False, False) == ("/home/u/Downloads/a.pdf", False)
        assert dlp.target_path("/home/u/Downloads", "a.pdf", True, False)[1] is True
        for args in [("/home/u/Downloads", "a.pdf", True, True), ("/home/u/Downloads", "../a", False, False),
                     ("relative", "a", False, False), ("/home/u/Downloads", "..", False, False),
                     ("/home/u/Downloads", "", False, False)]:  # fmt: skip
            with pytest.raises(UnsafePath):
                dlp.target_path(*args)

    def test_staging(self):
        assert dlp.staging_dir("/c/staging", 7) == "/c/staging/req-7"
        with pytest.raises(UnsafePath):
            dlp.staging_dir("/c/staging", -1)
        assert dlp.is_inside("/c/staging", "/c/staging/req-7/a.pdf")
        assert not dlp.is_inside("/c/staging", "/c/staging/../x")
        assert not dlp.is_inside("/c/staging", "/c/staging")
        assert not dlp.is_inside("/c/staging", "relative")


class TestAudit:
    def test_intent_host_only(self):
        it = audev.intent(AuditType.NAV_BLOCKED, ServiceId.TEAMS, parse_url("https://x.com/p?token=secret"))
        assert it.host == "x.com" and it.scheme == "https" and "secret" not in repr(it)

    def test_mailto_scheme_only(self):
        it = audev.intent(AuditType.MAIL_COMPOSE, None, parse_url("mailto:a@b.com"))
        assert it.scheme == "mailto" and it.host is None

    def test_detail_only_for_permissions(self):
        with pytest.raises(ValueError):
            audev.intent(AuditType.NAV_BLOCKED, None, None, PermissionType.MIC)

    def test_stamp(self):
        ev = audev.stamp(audev.intent(AuditType.WIPE, None, None), datetime(2026, 1, 1, tzinfo=UTC))
        assert ev.time_utc.startswith("2026-01-01T00:00:00")
        with pytest.raises(ValueError):
            audev.stamp(audev.intent(AuditType.WIPE, None, None), datetime(2026, 1, 1))

    def test_record_escaped(self):
        ev = audev.stamp(audev.intent(AuditType.NAV_BLOCKED, None, None), datetime.now(UTC))
        ev = type(ev)(ev.etype, ev.service, "https", "a\nb\u2028c\u202ed" + "x" * 300, None, ev.time_utc)
        rec = audev.to_record(ev)
        assert rec["host"].startswith("abcd") and len(rec["host"]) == 255 and rec["type"] == "NAV_BLOCKED"

    def test_redact(self):
        text = (
            'File "/home/u/x.py", line 1\nGET https://login.microsoftonline.com/common/x?code=abc '
            "user a.b@contoso.com id 12345678-1234-1234-1234-123456789abc token "
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlX2xvbmdfdmFsdWU "
            "/var/home/u/y /run/user/1000/z wss://teams.microsoft.com/socket file:///etc/x "
            "contoso.sharepoint.com/sites/secret navigation_policy_module"
        )
        r = audev.redact_text(text, ("/home/u", "/var/home/u"), "/run/user/1000")
        t = r.text
        for leak in ("code=abc", "a.b@contoso.com", "12345678-1234", "eyJ", "/home/u", "/run/user/1000",
                     "/socket", "/etc/x", "sites/secret"):  # fmt: skip
            assert leak not in t, leak
        assert "<url:login.microsoftonline.com>" in t and "<email>" in t and "<guid>" in t and "~/" in t
        assert "<runtime>" in t and "navigation_policy_module" in t

    def test_crash_summary(self):
        tb = 'Traceback (most recent call last):\n  File "~/m.py", line 3, in f\nValueError: bad'
        s = audev.crash_summary(RedactedText(tb), "0.1")
        assert s.startswith("m365linux 0.1: ValueError: bad") and "line 3" in s and "\n" not in s
        assert len(audev.crash_summary(RedactedText("x" * 5000), "0.1", 200)) == 200
        with pytest.raises(ValueError):
            audev.crash_summary(RedactedText(""), "0.1", 100)
        with pytest.raises(TypeError):
            audev.crash_summary("raw text", "0.1")  # type: ignore[arg-type]


class TestMessages:
    def test_every_key_renders(self):
        params = {"service": "Teams", "remaining": "2", "name": "a.pdf", "host": "x.com", "site": "contoso",
                  "version": "1.0", "check": "sandbox", "what": "settings", "devices": "camera",
                  "command": "sudo snap connect m365linux:camera", "switches": "“Use your camera”"}  # fmt: skip
        for k in MessageKey:
            m = msg.message(k, **params)
            assert m.what and m.why and m.action

    def test_missing_param(self):
        with pytest.raises(ValueError):
            msg.message(MessageKey.OFFLINE)

    def test_controls_stripped(self):
        assert "\u202e" not in msg.message(MessageKey.OFFLINE, service="a\u202eb").what

    def test_unknown(self):
        with pytest.raises(UnknownMessage):
            msg.message("nope")  # type: ignore[arg-type]

    def test_rule(self):
        assert msg.check_message_rule() == []
        bad = {MessageKey.OFFLINE: ("t", "see https://x.com", "w", "a", None)}
        out = msg.check_message_rule(bad)
        assert any("OFFLINE" in x and "address" in x for x in out) and any("missing" in x for x in out)
        assert msg.check_message_rule({**dict.fromkeys(MessageKey, ("t", "", "w", "a", None))})


class TestPaths:
    def test_defaults(self):
        p = app_paths({"HOME": "/home/u"})
        assert p.profile == "/home/u/.local/share/m365linux/profile"
        assert p.staging == "/home/u/.cache/m365linux/staging"
        assert p.runtime == "/home/u/.local/state/m365linux/run"
        assert p.settings_file.startswith("/home/u/.config/m365linux/")

    def test_overrides_and_relative_ignored(self):
        p = app_paths({"HOME": "/home/u", "XDG_DATA_HOME": "/d", "XDG_CACHE_HOME": "rel",
                       "XDG_RUNTIME_DIR": "/run/user/1000", "XDG_STATE_HOME": "/s/../t"})  # fmt: skip
        assert p.data == "/d/m365linux" and p.cache == "/home/u/.cache/m365linux"
        assert p.runtime == "/run/user/1000/m365linux" and p.state == "/t/m365linux"

    def test_missing_home(self):
        for env in ({}, {"HOME": "rel"}):
            with pytest.raises(ValueError):
                app_paths(env)

    def test_wipe_list(self):
        p = app_paths({"HOME": "/home/u"})
        w = wipe_list(p)
        assert p.profile in w and p.cache in w and p.profile_state_file in w
        for kept in (p.settings_file, p.audit_dir, p.crash_dir, p.wipe_marker, p.lock_file, p.config):
            assert not any(kept == x or kept.startswith(x + "/") for x in w), kept


class TestReprs:
    def test_events_hide_paths(self):
        for obj in (
            NavigationEvent("https://h.com/secret?t=1", FrameKind.MAIN, NavType.LINK, True),
            NewWindowEvent("https://u:p@h.com/secret", True),
            CommitEvent("https://h.com/secret#x", FrameKind.MAIN),
            NavDecision(NavDecisionKind.OPEN_IN_BROWSER, url="https://h.com/secret"),
            WindowResult(WindowDecisionKind.OPEN_IN_BROWSER, url="https://h.com/secret"),
            NavigationEvent("mailto:secret@x.com", FrameKind.MAIN, NavType.LINK, True),
        ):
            assert "secret" not in repr(obj) and "secret" not in str(obj)
        assert "<?>" in repr(CommitEvent("garbage", FrameKind.MAIN))

    def test_errors_carry_codes_only(self):
        e = InvalidUrl()
        assert str(e) == "invalid_url" and isinstance(e, DomainError)


def test_tab_bar_setting_validated():
    from m365linux.domain import workspace as ws_domain

    s, replaced = ws_domain.validate_settings({"tab_bar": "autohide"})
    assert s.tab_bar == "autohide" and not replaced
    s, replaced = ws_domain.validate_settings({"tab_bar": "floating"})
    assert s.tab_bar == "fixed" and replaced == ("tab_bar",)
    assert ws_domain.settings_to_raw(s)["tab_bar"] == "fixed"
