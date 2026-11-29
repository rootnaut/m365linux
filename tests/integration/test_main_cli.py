"""MOD-MAIN start paths that never open a window (subprocess, isolated HOME)."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest


def run(tmp_path, *args):
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", ""), "XDG_RUNTIME_DIR": ""}
    cmd = [sys.executable, "-m", "m365linux", *args]  # fixed test arguments only
    return subprocess.run(cmd, check=False, env=env, capture_output=True, text=True, timeout=60)  # noqa: S603


def test_version(tmp_path):
    r = run(tmp_path, "--version")
    assert r.returncode == 0 and r.stdout.startswith("m365linux ")


@pytest.mark.parametrize("args", [("--bogus",), ("--no-sandbox",), ("--check", "--version")])
def test_unknown_or_extra_arguments_refused(tmp_path, args):
    r = run(tmp_path, *args)
    assert r.returncode == 64 and "Unknown option" in r.stderr


def test_check_prints_report(tmp_path):
    r = run(tmp_path, "--check")
    assert r.returncode in (0, 1) and "Qt WebEngine" in r.stdout and "sandbox support" in r.stdout


def test_restart_command_ignores_planted_module(tmp_path):
    """Restart/autostart use isolated mode: a m365linux.py in the working folder is never imported."""
    from m365linux.main.gui import SELF_ARGS

    (tmp_path / "m365linux.py").write_text('raise SystemExit("HIJACKED")')
    cmd = [sys.executable, *SELF_ARGS, "--version"]
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "")}
    r = subprocess.run(cmd, check=False, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)  # noqa: S603
    assert r.returncode == 0 and "HIJACKED" not in r.stderr


# ---------------------------------------------------------------- the same paths in-process (counted by coverage)
def test_main_in_process_version_and_refusal(capsys):
    from m365linux.main import EXIT_REFUSED, main

    assert main(["m365linux", "--version"]) == 0 and capsys.readouterr().out.startswith("m365linux ")
    assert main(["m365linux", "--no-sandbox"]) == EXIT_REFUSED
    assert "Unknown option" in capsys.readouterr().err


def test_main_runs_gui_or_check_and_reports_crash(monkeypatch, tmp_path):
    import m365linux.main as m
    from m365linux.boot import guard as g
    from m365linux.domain.paths import app_paths

    paths = app_paths({"HOME": str(tmp_path)})
    fd = os.open(str(tmp_path / "lock"), os.O_CREAT | os.O_RDWR, 0o600)
    monkeypatch.setattr(m.guard, "run", lambda argv: g.BootResult(g.Mode.NORMAL, paths=paths, lock_fd=fd))
    monkeypatch.setattr(m, "_run_gui", lambda res: 0)
    assert m.main(["m365linux"]) == 0  # lock fd closed afterwards
    monkeypatch.setattr(m.guard, "run", lambda argv: g.BootResult(g.Mode.NORMAL, paths=paths))
    monkeypatch.setattr(m, "_run_gui", lambda res: 1 / 0)
    assert m.main(["m365linux"]) == m.EXIT_CRASH
    monkeypatch.setattr(m.guard, "run", lambda argv: g.BootResult(g.Mode.CHECK, paths=paths))
    monkeypatch.setattr(m, "_run_check", lambda: 7)
    assert m.main(["m365linux", "--check"]) == 7


def test_run_check_in_process(monkeypatch, capsys):
    import m365linux.main as m

    for env in ({"XDG_SESSION_TYPE": "wayland"}, {"DISPLAY": ":0"}, {}):
        for k in ("XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert m._run_check() in (0, 1)
    out = capsys.readouterr().out
    assert "Qt WebEngine: 6." in out and "display" in out


def test_run_gui_delegates_to_phase_two(monkeypatch):
    import m365linux.main as m
    from m365linux.main import gui

    monkeypatch.setattr(gui, "run", lambda res: 5)
    assert m._run_gui(None) == 5  # type: ignore[arg-type]


@pytest.mark.engine
def test_sigterm_quits_cleanly(tmp_path):
    """Logout/shutdown must not kill the app mid-write (D-098; teams-for-linux #1357)."""
    import signal
    import time

    if not os.environ.get("DISPLAY"):
        pytest.skip("needs a display (xvfb-run)")
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", ""), "XDG_RUNTIME_DIR": "",
           "DISPLAY": os.environ["DISPLAY"], "XAUTHORITY": os.environ.get("XAUTHORITY", "")}  # fmt: skip
    p = subprocess.Popen([sys.executable, "-m", "m365linux"], env=env, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)  # fmt: skip
    try:
        time.sleep(6)  # window up, sandbox gate passed
        p.send_signal(signal.SIGTERM)
        assert p.wait(timeout=20) == 0  # quit through Qt, not killed by the signal (-15)
    finally:
        if p.poll() is None:
            p.kill()
