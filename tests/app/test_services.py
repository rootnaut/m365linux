"""L3 services: session, organisation, downloads, crash, update, system check."""

from __future__ import annotations

import time

from m365linux.app.ports import NetError
from m365linux.app.services import (
    MAX_ISSUE_URL,
    ORG_LOOKUP_TIMEOUT_S,
    SIGNOUT_FAILED_SUFFIX,
    SIGNOUT_TIMEOUT_S,
    CrashService,
    DownloadService,
    OrgService,
    SessionService,
    SystemCheck,
    UpdateService,
    parse_version,
)
from m365linux.app.types import CheckResult
from m365linux.domain import catalogue as cat
from m365linux.domain.paths import app_paths
from m365linux.domain.types import LoadResult, OrgHosts
from m365linux.domain.url import parse_url

from .fakes import FakeAudit, FakeBrowser, FakeClock, FakeDialogs, FakeFiles, FakeRestart, FakeView

PATHS = app_paths({"HOME": "/home/u", "XDG_RUNTIME_DIR": "/run/user/1000"})
CANDIDATE = parse_url("https://contoso-my.sharepoint.com/personal/u")


# ---------------------------------------------------------------- MOD-SES
class TestSession:
    def make(self, marker_ok=True):
        files, audit, clock, restart = FakeFiles(marker_ok=marker_ok), FakeAudit(), FakeClock(), FakeRestart()
        return SessionService(files, audit, clock, restart, PATHS, FakeView()), files, audit, clock, restart

    def test_marker_first(self):
        s, files, *_ = self.make()
        assert s.write_intent_marker() and files.markers == [PATHS.wipe_marker]
        s2, files2, *_ = self.make(marker_ok=False)
        assert not s2.write_intent_marker() and files2.markers == []

    def test_server_signout_ok_restarts(self):
        s, files, audit, clock, restart = self.make()
        loads = []
        s.begin_server_signout(7, lambda p, u: loads.append((p, u)))
        assert loads == [(7, cat.sign_out_url())] and restart.count == 0
        s.on_load_finished(7, LoadResult.OK)
        assert restart.count == 1 and "SIGNOUT" in audit.types()
        assert not any(m.endswith(SIGNOUT_FAILED_SUFFIX) for m in files.markers)
        clock.advance(SIGNOUT_TIMEOUT_S)  # timer cancelled; nothing happens twice
        assert restart.count == 1

    def test_timeout_or_offline_still_restarts_and_records_failure(self):
        s, files, _audit, clock, restart = self.make()
        s.begin_server_signout(7, lambda p, u: None)
        clock.advance(SIGNOUT_TIMEOUT_S)
        assert restart.count == 1 and files.markers[-1].endswith(SIGNOUT_FAILED_SUFFIX)
        s2, _, _, _, restart2 = self.make()
        s2.begin_server_signout(None, lambda p, u: None)
        assert restart2.count == 1

    def test_page_closed_or_load_error(self):
        s, _f, _a, _c, restart = self.make()
        s.begin_server_signout(7, lambda p, u: None)
        s.on_closed(8)  # other page: ignored
        assert restart.count == 0
        s.on_closed(7)
        assert restart.count == 1


# ---------------------------------------------------------------- MOD-ORG
class TestOrg:
    def make(self):
        dialogs, audit, clock, results = FakeDialogs(), FakeAudit(), FakeClock(), []
        org = OrgService(dialogs, audit, clock, lambda h, p: results.append((h, p)))
        return org, dialogs, audit, clock, results

    def test_confirmed(self):
        org, dialogs, audit, _, results = self.make()
        org.start(5)
        org.on_org_candidate(6, CANDIDATE)  # foreign page ignored
        assert dialogs.orgs == []
        org.on_org_candidate(5, CANDIDATE)
        org.on_org_candidate(5, parse_url("https://evil-my.sharepoint.com/"))  # only the first counts
        assert len(dialogs.orgs) == 1
        hosts, answer = dialogs.orgs[0]
        assert hosts == OrgHosts("contoso.sharepoint.com", "contoso-my.sharepoint.com")
        answer(True)
        assert results == [(hosts, 5)] and "ORG_CONFIRMED" in audit.types() and not org.active

    def test_rejected_invalid_and_timeout(self):
        org, dialogs, audit, clock, results = self.make()
        org.start(5)
        org.on_org_candidate(5, CANDIDATE)
        dialogs.orgs[0][1](False)
        assert results == [(None, 5)] and "ORG_REJECTED" in audit.types()
        org.start(9)
        org.on_org_candidate(9, parse_url("https://contoso.sharepoint.com/"))  # not a -my host
        assert results[-1] == (None, 9)
        org.start(11)
        clock.advance(ORG_LOOKUP_TIMEOUT_S)
        assert results[-1] == (None, 11)

    def test_own_addresses_ask_the_launcher_for_sharepoint(self):
        dialogs, audit, clock, results, loads = FakeDialogs(), FakeAudit(), FakeClock(), [], []
        org = OrgService(
            dialogs, audit, clock, lambda h, p: results.append((h, p)), load=lambda p, u: loads.append((p, u))
        )
        org.start(5)
        org.on_org_candidate(5, parse_url("https://mydocs.contoso.com/personal/x"))
        assert loads == [(5, cat.ORG_SITE_LOOKUP_URL)] and dialogs.orgs == []
        org.on_org_candidate(5, parse_url("https://mydocs.contoso.com/"))  # the same address twice: not SharePoint
        assert results == [(None, 5)]
        org.start(7)
        org.on_org_candidate(7, parse_url("https://mydocs.contoso.com/personal/x"))
        clock.advance(ORG_LOOKUP_TIMEOUT_S - 1)
        org.on_org_candidate(7, parse_url("https://sites.contoso.com/_layouts/15/sharepoint.aspx"))
        hosts, answer = dialogs.orgs[0]
        answer(True)
        assert hosts == OrgHosts("sites.contoso.com", "mydocs.contoso.com") and results[-1] == (hosts, 7)

    def test_closing_while_asking_waits_for_answer(self):
        org, dialogs, _a, _c, results = self.make()
        org.start(5)
        org.on_org_candidate(5, CANDIDATE)
        org.on_closed(5)
        assert results == []
        dialogs.orgs[0][1](True)
        assert results[0][0] is not None


# ---------------------------------------------------------------- MOD-DL
STAGING = "/home/u/.cache/m365linux/staging"


class TestDownloads:
    def make(self):
        dialogs, files, view, audit, clock = FakeDialogs(), FakeFiles(), FakeView(), FakeAudit(), FakeClock()
        dl = DownloadService(dialogs, files, view, audit, clock, STAGING, "/home/u/Downloads")
        return dl, dialogs, files, view, audit

    def staged(self, rid, name="report.pdf"):
        return f"{STAGING}/{rid}/{name}"

    def test_normal_save(self):
        dl, dialogs, files, _, audit = self.make()
        dl.on_staged(1, self.staged(1), "report.pdf")
        name, dangerous, default_dir, answer = dialogs.downloads[0]
        assert (name, dangerous, default_dir) == ("report.pdf", False, "/home/u/Downloads")
        answer("/home/u/Downloads/report.pdf")
        assert files.moved == [(self.staged(1), "/home/u/Downloads/report.pdf", False)]
        assert "DOWNLOAD_SAVED" in audit.types()

    def test_staged_outside_request_folder_refused(self):
        dl, dialogs, files, _, audit = self.make()
        dl.on_staged(1, f"{STAGING}/2/x.pdf", "x.pdf")
        dl.on_staged(3, "/tmp/x.pdf", "x.pdf")
        assert (
            dialogs.downloads == [] and files.deleted == [] and audit.types().count("DOWNLOAD_REFUSED") == 2
        )  # never delete outside the own folder

    def test_cancel_deletes_staged(self):
        dl, dialogs, files, _, audit = self.make()
        dl.on_staged(1, self.staged(1), "a.pdf")
        dialogs.downloads[0][3](None)
        assert files.deleted == [self.staged(1)] and "DOWNLOAD_CANCELLED" in audit.types()

    def test_rename_to_dangerous_type_warns_again(self):
        dl, dialogs, files, _, _ = self.make()
        dl.on_staged(1, self.staged(1), "notes.txt")
        dialogs.downloads[0][3]("/home/u/Downloads/notes.sh")
        assert len(dialogs.downloads) == 2 and dialogs.downloads[1][1] is True
        dialogs.downloads[1][3]("/home/u/Downloads/notes.sh")
        assert files.moved[-1][1] == "/home/u/Downloads/notes.sh"

    def test_overwrite_and_symlink(self):
        dl, dialogs, files, view, _ = self.make()
        files.existing.add("/home/u/Downloads/a.pdf")
        dl.on_staged(1, self.staged(1), "a.pdf")
        dialogs.downloads[0][3]("/home/u/Downloads/a.pdf")
        _path, answer = dialogs.overwrites[0]
        answer(False)
        assert files.moved == [] and files.deleted == [self.staged(1)]
        files.symlinks.add("/home/u/Downloads/b.pdf")
        dl.on_staged(2, self.staged(2, "b.pdf"), "b.pdf")
        dialogs.downloads[1][3]("/home/u/Downloads/b.pdf")
        assert view.messages and files.moved == []

    def test_one_dialog_at_a_time_and_cancel_all(self):
        dl, dialogs, files, _, _ = self.make()
        dl.on_staged(1, self.staged(1), "a.pdf")
        dl.on_staged(2, self.staged(2), "b.pdf")
        assert len(dialogs.downloads) == 1
        dl.cancel_all()
        assert set(files.deleted) == {self.staged(1), self.staged(2)}
        dialogs.downloads[0][3]("/home/u/Downloads/a.pdf")  # late answer ignored
        assert files.moved == []

    def test_move_failure_reports(self):
        dl, dialogs, files, view, _ = self.make()
        files.move_ok = False
        dl.on_staged(1, self.staged(1), "a.pdf")
        dialogs.downloads[0][3]("/home/u/Downloads/a.pdf")
        assert view.messages and self.staged(1) in files.deleted


# ---------------------------------------------------------------- MOD-CRASH
class FakeCrashStore:
    def __init__(self, fail=False):
        self.records: list[str] = []
        self.offered = False
        self.fail = fail

    def write(self, text):
        if self.fail:
            raise OSError
        self.records.append(text)

    def newest_unoffered(self):
        return None if self.offered or not self.records else self.records[-1]

    def mark_offered(self):
        self.offered = True


class TestCrash:
    def make(self, url="https://example.org/project/issues/new", fail=False):
        store, dialogs, browser, audit, clock = (
            FakeCrashStore(fail),
            FakeDialogs(),
            FakeBrowser(),
            FakeAudit(),
            FakeClock(),
        )
        c = CrashService(store, dialogs, browser, audit, clock, ("/home/u",), "/run/user/1000", "0.1.0", url)
        return c, store, dialogs, browser, audit

    def boom(self):
        try:
            raise ValueError("token=" + "A" * 40 + " in /home/u/Documents/salary.xlsx")
        except ValueError as e:
            return type(e), e, e.__traceback__

    def test_record_is_redacted(self):
        c, store, *_rest, audit = self.make()
        c.record(*self.boom())
        text = store.records[0]
        assert "salary" not in text and "A" * 40 not in text and "CRASH" in audit.types()

    def test_record_never_raises(self):
        c, *_ = self.make(fail=True)
        c.record(*self.boom())

    def test_report_flow(self):
        c, store, dialogs, browser, _ = self.make()
        c.record(*self.boom())
        assert c.has_unoffered()
        c.offer_report()
        _text, answer = dialogs.crash[0]
        answer(True)
        assert store.offered and len(browser.opened) == 1 and len(browser.opened[0]) <= MAX_ISSUE_URL
        assert "salary" not in browser.opened[0]

    def test_decline_and_disabled(self):
        c, store, dialogs, browser, _ = self.make()
        c.record(*self.boom())
        c.offer_report()
        dialogs.crash[0][1](False)
        assert store.offered and browser.opened == []
        c2, _store2, dialogs2, browser2, _ = self.make(url="")
        c2.record(*self.boom())
        c2.offer_report()
        assert dialogs2.crash == [] and browser2.opened == []  # no repository yet: no dialog at all (D-099)
        assert c2.has_unoffered()  # the record stays on this computer


# ---------------------------------------------------------------- MOD-UPD
class FakeNet:
    def __init__(self, text="0.2.0\n", fail=False):
        self.text, self.fail, self.calls = text, fail, 0

    def get_text(self, url, max_bytes, timeout_s):
        self.calls += 1
        if self.fail:
            raise NetError
        return self.text


class TestUpdate:
    def make(self, net):
        view, browser, clock = FakeView(), FakeBrowser(), FakeClock()
        u = UpdateService(net, view, browser, clock, "0.1.0", "https://example.org/v", "https://example.org/rel")
        return u, view, browser, clock

    def test_parse_version(self):
        assert parse_version("1.2.3\n") == (1, 2, 3)
        for bad in ("1.2.3\n\n", "1.2", "v1.2.3", "1.2.3 ", "١.٢.٣", "1.2.3.4"):
            assert parse_version(bad) is None

    def test_opted_out_never_calls(self):
        net = FakeNet()
        u, *_ = self.make(net)
        u.check_now()
        assert net.calls == 0

    def test_newer_version_offers_release_page(self):
        u, view, browser, clock = self.make(FakeNet("0.2.0\n"))
        u.set_opt_in(True)
        clock.advance(60)
        assert view.messages and view.actions[0] is not None
        view.actions[0]()
        assert browser.opened == ["https://example.org/rel"]

    def test_check_button_tells_each_result_without_opting_in(self):
        """Settings' Check for updates button (owner, 2026-12-19): one check, opted in or not, off the UI thread."""
        for net, told in ((FakeNet("0.2.0\n"), ("0.2.0", True)), (FakeNet("0.1.0"), (None, True)),
                          (FakeNet("<html>"), (None, False)), (FakeNet(fail=True), (None, False))):  # fmt: skip
            u, view, _, clock = self.make(net)
            got = []
            u.check_manually(lambda *answer, got=got: got.append(answer))
            for _ in range(200):
                if got:
                    break
                time.sleep(0.01)
                clock.advance(0.1)
            assert got == [told] and not u.enabled
            assert bool(view.messages) is (told[0] is not None)  # a newer version also shows the usual notice

    def test_same_garbage_or_error_silent(self):
        for net in (FakeNet("0.1.0"), FakeNet("<html>"), FakeNet(fail=True)):
            u, view, *_ = self.make(net)
            u.set_opt_in(True)
            u.check_now()
            assert view.messages == []


# ---------------------------------------------------------------- MOD-CHECK
class FakeReport:
    def __init__(self):
        self.lines = []

    def line(self, r):
        self.lines.append(r)

    def finish(self, ok):
        return 0 if ok else 1


class TestCheck:
    def test_exit_codes(self):
        class P:
            def __init__(self, checks=None, fail=False):
                self.checks, self.fail = checks, fail

            def system_checks(self):
                if self.fail:
                    raise RuntimeError
                return self.checks

        ok = (CheckResult("session", True, "x11"),)
        bad = (*ok, CheckResult("sandbox", False, "no", "sandbox"))
        assert SystemCheck(P(ok), FakeReport()).run() == 0
        rep = FakeReport()
        assert SystemCheck(P(bad), rep).run() == 1 and len(rep.lines) == 2
        assert SystemCheck(P(fail=True), FakeReport()).run() == 1
