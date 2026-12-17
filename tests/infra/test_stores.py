"""MOD-CFG / MOD-AUDIT / MOD-NET / MOD-CLI adapters with real files in tmp_path."""

from __future__ import annotations

import io
import json
import os
import stat

import pytest

from m365linux.app.common import profile_from_raw
from m365linux.app.ports import NetError
from m365linux.app.types import CheckResult, ProfileState
from m365linux.domain import workspace as ws_domain
from m365linux.domain.types import AuditEvent, AuditType, OrgHosts, PermissionType, ServiceId, Settings
from m365linux.infra import audit as audit_mod
from m365linux.infra.audit import JsonlAudit
from m365linux.infra.cli import CliReport
from m365linux.infra.net import HttpsClient
from m365linux.infra.stores import CrashStore, IniStore, LocalFiles


def mode(p) -> int:
    return stat.S_IMODE(os.lstat(p).st_mode)


# ---------------------------------------------------------------- MOD-CFG
class TestIniStore:
    def store(self, tmp_path):
        return IniStore(str(tmp_path / "settings.ini"), str(tmp_path / "profile-state.ini"))

    def test_settings_round_trip_0600(self, tmp_path):
        st = self.store(tmp_path)
        s = Settings(visible=frozenset({ServiceId.TEAMS}), suspend_delay_s=300, update_opt_in=False)
        st.save_settings(s)
        loaded, replaced = ws_domain.validate_settings(st.load_settings())
        assert loaded == s and not replaced and mode(tmp_path / "settings.ini") == 0o600

    def test_profile_round_trip(self, tmp_path):
        st = self.store(tmp_path)
        p = ProfileState(org=OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com"), personal=True,
                         snap_notice_shown=True)
        st.save_profile_state(p)
        loaded, dropped = profile_from_raw(st.load_profile_state())
        assert loaded.org == p.org and loaded.personal and loaded.snap_notice_shown and dropped == 0

    def test_missing_file_is_defaults(self, tmp_path):
        assert self.store(tmp_path).load_settings() == {}

    def test_corrupt_values_become_secure_defaults(self, tmp_path):
        (tmp_path / "settings.ini").write_text('[General]\nnotifications=not-json{\nsuspend_delay_s="-5"\nzzz=1\n')
        raw = self.store(tmp_path).load_settings()
        s, replaced = ws_domain.validate_settings(raw)
        assert s.notifications is True and s.suspend_delay_s >= 60 and replaced and "zzz" not in raw

    def test_symlinked_file_is_ignored_and_never_written(self, tmp_path):
        target = tmp_path / "elsewhere.ini"
        target.write_text("[General]\nnotifications=false\n")
        os.symlink(target, tmp_path / "settings.ini")
        st = self.store(tmp_path)
        assert st.load_settings() == {}
        with pytest.raises(OSError):
            st.save_settings(Settings())
        assert "false" in target.read_text()


class TestLocalFiles:
    def test_move_without_overwrite(self, tmp_path):
        f = LocalFiles()
        src, dst = tmp_path / "s", tmp_path / "d"
        src.write_text("x")
        assert f.move_staged(str(src), str(dst), False) and dst.read_text() == "x" and not src.exists()

    def test_no_overwrite_refuses_existing(self, tmp_path):
        f = LocalFiles()
        (tmp_path / "s").write_text("new")
        (tmp_path / "d").write_text("old")
        assert not f.move_staged(str(tmp_path / "s"), str(tmp_path / "d"), False)
        assert (tmp_path / "d").read_text() == "old"

    def test_overwrite_never_through_symlink(self, tmp_path):
        f = LocalFiles()
        (tmp_path / "s").write_text("new")
        victim = tmp_path / "victim"
        victim.write_text("keep")
        os.symlink(victim, tmp_path / "d")
        assert not f.move_staged(str(tmp_path / "s"), str(tmp_path / "d"), True)
        assert victim.read_text() == "keep"

    def test_source_symlink_refused(self, tmp_path):
        f = LocalFiles()
        (tmp_path / "secret").write_text("s")
        os.symlink(tmp_path / "secret", tmp_path / "s")
        assert not f.move_staged(str(tmp_path / "s"), str(tmp_path / "d"), False)

    def test_marker_0600_and_no_follow(self, tmp_path):
        f = LocalFiles()
        m = tmp_path / "wipe-pending"
        assert f.write_marker(str(m)) and f.has_marker(str(m)) and mode(m) == 0o600
        os.symlink(tmp_path / "x", tmp_path / "link")
        assert not f.write_marker(str(tmp_path / "link"))

    def test_delete_symlink_leaves_target(self, tmp_path):
        f = LocalFiles()
        (tmp_path / "t").write_text("t")
        os.symlink(tmp_path / "t", tmp_path / "l")
        f.delete_file(str(tmp_path / "l"))
        assert (tmp_path / "t").exists() and not os.path.lexists(tmp_path / "l")


class TestCrashStore:
    def test_offered_once_and_keeps_five(self, tmp_path):
        c = CrashStore(str(tmp_path / "crash"))
        assert c.newest_unoffered() is None
        for i in range(7):
            c.write(f"trace {i}")
        assert c.newest_unoffered() == "trace 6"
        c.mark_offered()
        assert c.newest_unoffered() is None
        assert len([n for n in os.listdir(tmp_path / "crash") if n.endswith(".txt")]) == 5


# ---------------------------------------------------------------- MOD-AUDIT
def ev(t=AuditType.NAV_BLOCKED):
    return AuditEvent(t, ServiceId.TEAMS, "https", "example.com", PermissionType.MIC, "2026-11-28T00:00:00Z")


class TestAudit:
    def test_jsonl_0600(self, tmp_path):
        a = JsonlAudit(str(tmp_path))
        a.write(ev())
        rec = json.loads(a.read_lines()[0])
        assert rec["type"] == "NAV_BLOCKED" and rec["service"] == "teams" and rec["detail"] == "mic"
        assert mode(a.path) == 0o600

    def test_rotation_keeps_five_files(self, tmp_path, monkeypatch):
        monkeypatch.setattr(audit_mod, "MAX_BYTES", 300)
        a = JsonlAudit(str(tmp_path))
        for _ in range(60):
            a.write(ev())
        files = sorted(os.listdir(tmp_path))
        assert files == ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2", "audit.jsonl.3", "audit.jsonl.4"]
        assert all(os.path.getsize(tmp_path / f) <= 300 for f in files)

    def test_write_failure_never_raises(self, tmp_path, capsys):
        a = JsonlAudit(str(tmp_path / "missing" / "dir"))
        a.write(ev())
        a.write(ev())
        assert capsys.readouterr().err.count("audit log could not be written") == 1

    def test_clear(self, tmp_path):
        a = JsonlAudit(str(tmp_path))
        a.write(ev())
        a.clear()
        assert a.read_lines() == []


# ---------------------------------------------------------------- MOD-NET / MOD-CLI
class TestNet:
    @pytest.mark.parametrize("url", ["http://example.com/v", "file:///etc/passwd", "ftp://x/y"])
    def test_https_only(self, url):
        with pytest.raises(NetError):
            HttpsClient().get_text(url, 100, 1.0)

    def test_unreachable_is_net_error(self):
        with pytest.raises(NetError):
            HttpsClient().get_text("https://127.0.0.1:9/", 100, 0.5)


class TestCli:
    def test_lines_and_exit_code(self):
        out = io.StringIO()
        r = CliReport(out, home_dirs=("/home/anna",))
        r.line(CheckResult("sandbox", True, "ok"))
        r.line(CheckResult("profile", False, "cannot read /home/anna/.local/x", "profile"))
        assert r.finish(False) == 1
        text = out.getvalue()
        assert text.splitlines()[0] == "[ OK ] sandbox: ok"  # plain text, not a repr (bug 2026-11-28)
        assert "[FAIL] profile" in text and "/home/anna" not in text
        assert "#profile" in text
