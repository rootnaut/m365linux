"""MOD-PLAT with a fake /proc tree; MOD-EXT address filter."""

from __future__ import annotations

import os

import pytest

from m365linux.infra.ext import DesktopBrowser, handoff_ok
from m365linux.infra.platform import LinuxPlatform, snap_confined, snap_connected

RENDERER, ZYGOTE = 5000, 4000
SNAP_CODE = "/snap/m365linux/x1/lib/python3.12/site-packages/m365linux/infra/platform.py"


def stat_line(pid, ppid, start):
    fields = ["S", str(ppid)] + ["0"] * 17 + [str(start)] + ["0"] * 10
    return f"{pid} (QtWebEngineProc ess) " + " ".join(fields)


def fake_proc(tmp_path, *, seccomp="2", same_ns=False, start=777, parent=None):
    proc = tmp_path / "proc"
    me = os.getpid()
    chain = {RENDERER: ZYGOTE, ZYGOTE: me if parent is None else parent}
    for pid, ppid in chain.items():
        d = proc / str(pid)
        (d / "ns").mkdir(parents=True)
        (d / "stat").write_text(stat_line(pid, ppid, start))
        (d / "status").write_text(f"Name:\tx\nSeccomp:\t{seccomp}\n")
        for kind in ("pid", "net"):
            os.symlink(f"{kind}:[1]" if same_ns else f"{kind}:[{pid}]", d / "ns" / kind)
    (proc / str(me)).mkdir()
    (proc / str(me) / "stat").write_text(stat_line(me, 1, 1))
    (proc / "self" / "ns").mkdir(parents=True)
    for kind in ("pid", "net"):
        os.symlink(f"{kind}:[1]", proc / "self" / "ns" / kind)
    return str(proc)


def plat(proc="/proc", name="xcb", ver="6.12.0", snap=False, connected=None):
    return LinuxPlatform({"HOME": "/home/u"}, lambda: name, lambda: ver, lambda: True, "m365linux", proc=proc,
                         snap=snap, connected=connected)  # fmt: skip


class TestSandbox:
    def test_ok(self, tmp_path):
        assert plat(fake_proc(tmp_path)).verify_sandbox(RENDERER, 777).ok

    @pytest.mark.parametrize(
        "kw, start",
        [({"seccomp": "0"}, 777), ({"same_ns": True}, 777), ({}, 778), ({"parent": 1}, 777)],
    )
    def test_fails_closed(self, tmp_path, kw, start):
        assert not plat(fake_proc(tmp_path, **kw)).verify_sandbox(RENDERER, start).ok

    def test_missing_process(self, tmp_path):
        assert not plat(fake_proc(tmp_path)).verify_sandbox(4242, 777).ok

    def test_real_proc_never_raises(self):
        assert plat().verify_sandbox(os.getpid(), 0).ok is False


class TestSnap:
    """ADR-0019: the Snap Store gives the engine no sandbox; in the snap, snapd's confinement is the boundary."""

    def label_file(self, tmp_path, text="", readable=True):
        attr = tmp_path / "proc" / "self" / "attr"
        attr.mkdir(parents=True)
        (attr / "current").write_text(text)
        if not readable:
            (attr / "current").chmod(0)
        return str(tmp_path / "proc")

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads the file anyway")
    def test_denied_label_read_in_the_snap_means_confined(self, tmp_path):
        # browser-support: "deny @{PROC}/@{pid}/attr/{,apparmor/}current r" [Verified 2026-12-16, snapd 2.78]
        proc = self.label_file(tmp_path, readable=False)
        assert snap_confined(proc, SNAP_CODE)
        assert not snap_confined(proc, "/opt/m365linux/lib/m365linux/infra/platform.py")  # not the snap's code

    @pytest.mark.parametrize(
        "text, confined",
        [("snap.m365linux.m365linux (enforce)\n", True), ("snap.m365linux.m365linux (complain)\n", False),
         ("snap.other.other (enforce)\n", False), ("unconfined\n", False)],
    )  # fmt: skip
    def test_readable_label_must_be_the_snaps_enforced_profile(self, tmp_path, text, confined):
        assert snap_confined(self.label_file(tmp_path, text), SNAP_CODE) is confined

    def test_no_apparmor_is_not_confined(self, tmp_path):
        assert not snap_confined(str(tmp_path), SNAP_CODE)

    def test_this_test_run_is_not_in_the_snap(self):
        assert not snap_confined()

    @pytest.mark.parametrize("kw, ok", [({"same_ns": True}, True), ({"same_ns": True, "seccomp": "0"}, False),
                                        ({"parent": 1}, False)])  # fmt: skip
    def test_gate_in_the_snap_needs_seccomp_but_no_own_namespaces(self, tmp_path, kw, ok):
        assert plat(fake_proc(tmp_path, **kw), snap=True).verify_sandbox(RENDERER, 777).ok is ok

    def test_snapctl_answers(self, tmp_path):
        fake = tmp_path / "snapctl"
        fake.write_text('#!/bin/sh\ncase "$2" in\n  network) exit 0;;\n  camera) exit 1;;\n'
                        '  *) echo "error: no such plug" >&2; exit 1;;\nesac\n')  # fmt: skip
        fake.chmod(0o755)
        assert snap_connected("network", str(fake)) is True
        assert snap_connected("camera", str(fake)) is False
        assert snap_connected("other", str(fake)) is None  # an error also exits 1, but says so [Verified]
        assert snap_connected("camera", str(tmp_path / "missing")) is None

    def test_only_plugs_snapd_reports_off_are_listed(self):
        answers = {"camera": False, "audio-record": True, "u2f-devices": None}
        assert plat(snap=True, connected=answers.get).snap_off(tuple(answers)) == ("camera",)
        assert plat(snap=False, connected=answers.get).snap_off(tuple(answers)) == ()

    def test_caps_name_camera_and_microphone_that_are_off(self):
        assert plat(snap=True, connected=lambda p: p != "audio-record").capabilities().snap_off == ("audio-record",)
        assert plat().capabilities().snap_off == ()

    def test_check_shows_the_snap_confinement_and_its_access(self):
        checks = {c.name: c for c in plat(snap=True, connected=lambda p: p == "camera").system_checks()}
        assert checks["sandbox support"].ok and "snap" in checks["sandbox support"].detail
        assert checks["snap: camera"].ok
        mic = checks["snap: microphone"]
        assert not mic.ok and "sudo snap connect m365linux:audio-record" in mic.detail
        assert not any(name.startswith("snap:") for name in (c.name for c in plat().system_checks()))


class TestCaps:
    @pytest.mark.parametrize(
        "name, display, share", [("xcb", "x11", True), ("wayland", "wayland", False), ("offscreen", "other", False)]
    )
    def test_display(self, name, display, share):
        c = plat(name=name).capabilities()
        assert (c.display, c.screenshare) == (display, share)

    def test_checks_report_old_qt(self):
        checks = {c.name: c for c in plat(ver="6.10.1").system_checks()}
        assert not checks["Qt WebEngine"].ok and checks["display"].ok

    def test_autostart(self, tmp_path):
        p = LinuxPlatform({"HOME": str(tmp_path)}, lambda: "xcb", lambda: "6.12", lambda: True, "m365linux")
        f = tmp_path / ".config" / "autostart" / "m365linux.desktop"
        assert p.set_autostart(True) and "Exec=m365linux" in f.read_text()
        assert "X-GNOME-Autostart-Delay=" in f.read_text()
        assert p.set_autostart(False) and not f.exists()


class TestExt:
    @pytest.mark.parametrize(
        "url, ok",
        [
            ("https://example.com/a?b=1", True),
            ("http://example.com/", True),
            ("file:///etc/passwd", False),
            ("javascript:alert(1)", False),
            ("mailto:a@b.c", False),
            ("https://exa mple.com/", False),
            ("https://teams.public.onecdn.static.microsoft/s?pc=" + "a" * 3000, True),  # Safe Links
            ("https://example.com/" + "a" * 9000, False),
            ("", False),
        ],
    )
    def test_filter(self, url, ok):
        assert handoff_ok(url) is ok

    def test_open_uses_opener_only_when_allowed(self):
        seen = []
        b = DesktopBrowser(opener=lambda q: seen.append(q.toString()) or True)
        assert b.open("https://example.com/") and not b.open("file:///x")
        assert seen == ["https://example.com/"]
