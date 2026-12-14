"""MOD-PLAT with a fake /proc tree; MOD-EXT address filter."""

from __future__ import annotations

import os

import pytest

from m365linux.infra.ext import DesktopBrowser, handoff_ok
from m365linux.infra.platform import LinuxPlatform

RENDERER, ZYGOTE = 5000, 4000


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


def plat(proc="/proc", name="xcb", ver="6.12.0"):
    return LinuxPlatform({"HOME": "/home/u"}, lambda: name, lambda: ver, lambda: True, "m365linux", proc=proc)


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
