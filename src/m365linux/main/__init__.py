"""MOD-MAIN — composition root (FN-MAIN-01, 02); implements RestartPort (P-13) and ClockPort (P-14).

Phase 1 is MOD-BOOT (standard library only, before Qt). Phase 2 imports Qt, builds every adapter,
coordinator and service, wires the ports and the direct adapter links (03 §2.3), and runs the
start-up gate. No business logic lives here.
"""

from __future__ import annotations

import logging
import os
import sys

from m365linux import __version__
from m365linux.boot import guard

log = logging.getLogger("m365linux")

EXIT_REFUSED = 64
EXIT_CRASH = 70

_REFUSALS = {
    guard.Refusal.ROOT: "Do not run this app as root. Start it as your normal user.",
    guard.Refusal.BAD_ARGS: "Unknown option. Use --check (system check), --version or --trace (diagnostics).",
    guard.Refusal.NO_HOME: "Your home folder could not be found (HOME is not set).",
    guard.Refusal.BAD_RUNTIME_DIR: "Your runtime folder (XDG_RUNTIME_DIR) is not private. Log out and in again.",
    guard.Refusal.ALREADY_RUNNING: "The app is already running. Look for it in your system tray.",
    guard.Refusal.DIRS: "The app could not create its private folders. Check that your disk is not full.",
}


def _hand_to_running(path: str, link: str) -> int:
    import socket

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3)
            s.connect(path)
            s.sendall(link.encode("utf-8") + b"\n")
    except OSError:
        print("m365linux: the running app did not respond. Try again in a moment.", file=sys.stderr)
        return EXIT_REFUSED
    return 0


# ---------------------------------------------------------------- FN-MAIN-01
def main(argv: list[str] | None = None) -> int:
    """``argv`` is the full argument vector including the program name, as MOD-BOOT expects."""
    logging.basicConfig(level=logging.WARNING, format="m365linux: %(levelname)s %(name)s: %(message)s")
    res = guard.run(list(sys.argv) if argv is None else argv)
    gui_mode = res.mode in (guard.Mode.NORMAL, guard.Mode.TRACE)
    if res.refusal is guard.Refusal.ALREADY_RUNNING and gui_mode and res.paths is not None:
        # Launcher or dock click while the app sits in the tray: an empty line just shows its window.
        return _hand_to_running(res.paths.link_socket, res.open_url or "")
    if res.refusal is not None:
        print(f"m365linux: {_REFUSALS.get(res.refusal, 'refused to start')}", file=sys.stderr)
        return EXIT_REFUSED
    if res.mode is guard.Mode.VERSION:
        print(f"m365linux {__version__}")
        return 0
    try:
        if res.mode is guard.Mode.CHECK:
            return _run_check()
        if res.mode is guard.Mode.TRACE:
            logging.getLogger("m365linux.trace").setLevel(logging.INFO)
        return _run_gui(res)
    except Exception:
        log.exception("unhandled error")
        return EXIT_CRASH
    finally:
        if res.lock_fd is not None:
            os.close(res.lock_fd)


def _run_check() -> int:
    from m365linux.app.services import SystemCheck
    from m365linux.infra.cli import CliReport
    from m365linux.infra.platform import LinuxPlatform

    session = os.environ.get("XDG_SESSION_TYPE", "")
    name = "wayland" if session == "wayland" or os.environ.get("WAYLAND_DISPLAY") else "xcb"
    if not os.environ.get("DISPLAY") and name == "xcb":
        name = ""

    def engine_version() -> str:
        from PySide6.QtWebEngineCore import qWebEngineVersion

        v: object = qWebEngineVersion()
        return v if isinstance(v, str) else bytes(v).decode()  # type: ignore[call-overload]

    platform = LinuxPlatform(os.environ, lambda: name, engine_version,
                             lambda: bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")), "m365linux")  # fmt: skip
    return SystemCheck(platform, CliReport()).run()


# ---------------------------------------------------------------- FN-MAIN-02
def _run_gui(res: guard.BootResult) -> int:
    from m365linux.main import gui  # Qt is imported only now, after MOD-BOOT phase 1 (D-063)

    return gui.run(res)
