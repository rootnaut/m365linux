"""MOD-PLAT — Linux platform facts and checks (FN-PLAT-01…04); PlatformPort (P-10).

Reads ``/proc`` and environment only; in the snap it also asks ``snapctl`` about the snap's plugs. Everything
unknown fails closed: the sandbox is "missing" unless every check passes [Verified method: SPIKE-001 E9 —
separate user/PID/network namespaces + seccomp 2]. In the snap, snapd's confinement takes the place of the
engine's own namespaces (ADR-0019).
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence

from m365linux.app.types import CheckResult, PlatformCaps, SandboxStatus
from m365linux.domain.msg import SNAP_ACCESS, SNAP_SWITCH, snap_command

UDEV_DIRS = ("/usr/lib/udev/rules.d", "/lib/udev/rules.d", "/etc/udev/rules.d")
FIDO_RULES = ("60-fido-id.rules", "70-u2f.rules", "70-uaccess.rules")
MIN_QT = (6, 12)
SNAPCTL = "/usr/bin/snapctl"
SNAP_MOUNTS = ("/snap/m365linux/", "/var/lib/snapd/snap/m365linux/")  # root-owned; only snapd mounts there
_SNAP_LABEL = re.compile(r"snap\.m365linux\.[a-z0-9-]+ \(enforce\)")
CALL_PLUGS = ("camera", "audio-record")  # Teams calls


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read(64 * 1024)
    except OSError:
        return None


def snap_confined(proc: str = "/proc", code: str = __file__) -> bool:
    """This code runs from the m365linux snap under snapd's AppArmor confinement (ADR-0019).

    The snap's profile does not even let it read its own label (browser-support: "deny @{PROC}/@{pid}/attr/...
    r") [Verified 2026-12-16, snapd 2.78]; a process without AppArmor confinement can always read it."""
    if not os.path.realpath(code).startswith(SNAP_MOUNTS):
        return False
    try:
        with open(f"{proc}/self/attr/current", encoding="ascii", errors="replace") as f:
            label = f.read(256).strip("\x00\n ")
    except PermissionError:
        return True
    except OSError:
        return False
    return _SNAP_LABEL.fullmatch(label) is not None  # should snapd ever allow the read


def snap_connected(plug: str, snapctl: str = SNAPCTL) -> bool | None:
    """Is this plug of the snap connected? None when snapctl gives no clear answer: exit 0 = connected, exit 1
    without output = not connected; errors also exit 1, but say why [Verified 2026-12-16]."""
    try:
        r = subprocess.run(  # noqa: S603 — fixed program, our own plug names, no shell
            [snapctl, "is-connected", plug], capture_output=True, timeout=2, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode == 0:
        return True
    return False if r.returncode == 1 and not (r.stdout or r.stderr) else None


class LinuxPlatform:
    def __init__(
        self,
        env: Mapping[str, str],
        platform_name: Callable[[], str],
        engine_version: Callable[[], str],
        notifications_available: Callable[[], bool],
        autostart_exec: str,
        proc: str = "/proc",
        snap: bool | None = None,
        connected: Callable[[str], bool | None] | None = None,
    ) -> None:
        self._env = env
        self._platform_name = platform_name
        self._engine_version = engine_version
        self._notify_ok = notifications_available
        self._exec = autostart_exec
        self._proc = proc
        self._snap = snap_confined(proc) if snap is None else snap
        self._connected = connected or snap_connected

    # ------------------------------------------------------------ FN-PLAT-01
    def display(self) -> str:
        name = ""
        try:
            name = self._platform_name()
        except Exception:
            name = ""
        if name == "xcb":
            return "x11"
        if name.startswith("wayland"):
            return "wayland"
        return "other"

    def capabilities(self) -> PlatformCaps:
        d = self.display()
        off = self.snap_off(CALL_PLUGS)
        if d == "x11":
            return PlatformCaps(d, screenshare=True, snap_off=off)
        reason = "wayland" if d == "wayland" else "unknown_display"
        return PlatformCaps(d, screenshare=False, screenshare_reason=reason, snap_off=off)  # ADR-0015: X11 only

    def snap_off(self, plugs: Sequence[str]) -> tuple[str, ...]:
        """Of these plugs, the ones snapd reports as not connected; none outside the snap."""
        return tuple(p for p in plugs if self._connected(p) is False) if self._snap else ()

    # ------------------------------------------------------------ FN-PLAT-02
    def _stat_fields(self, pid: int) -> list[str] | None:
        raw = _read(f"{self._proc}/{pid}/stat")
        if raw is None or ")" not in raw:
            return None
        return raw[raw.rindex(")") + 2 :].split()  # fields from #3 (state) on; comm may contain spaces

    def start_time(self, pid: int) -> int | None:
        f = self._stat_fields(pid)
        try:
            return int(f[19]) if f else None  # field 22: starttime
        except (IndexError, ValueError):
            return None

    def _ppid(self, pid: int) -> int | None:
        f = self._stat_fields(pid)
        try:
            return int(f[1]) if f else None
        except (IndexError, ValueError):
            return None

    def _is_descendant(self, pid: int, depth: int = 6) -> bool:
        me = os.getpid()
        cur: int | None = pid
        for _ in range(depth):
            cur = self._ppid(cur) if cur else None
            if cur is None or cur <= 1:
                return False
            if cur == me:
                return True
        return False

    def _ns(self, pid: int | str, kind: str) -> str | None:
        try:
            return os.readlink(f"{self._proc}/{pid}/ns/{kind}")
        except OSError:
            return None

    def verify_sandbox(self, pid: int, start_time: int) -> SandboxStatus:
        if pid <= 1:
            return SandboxStatus(False, "no renderer process")
        if self.start_time(pid) != start_time:
            return SandboxStatus(False, "renderer process changed")
        if not self._is_descendant(pid):
            return SandboxStatus(False, "renderer is not ours")
        status = _read(f"{self._proc}/{pid}/status") or ""
        seccomp = next((ln.split(":", 1)[1].strip() for ln in status.splitlines() if ln.startswith("Seccomp:")), "")
        if seccomp != "2":
            return SandboxStatus(False, "no seccomp filter")
        if self._snap:  # ADR-0019: no engine sandbox in the snap; the renderer inherits snapd's confinement
            return SandboxStatus(True, "snap confinement + seccomp")
        for kind in ("pid", "net"):
            mine, theirs = self._ns("self", kind), self._ns(pid, kind)
            if mine is None or theirs is None or mine == theirs:
                return SandboxStatus(False, f"{kind} namespace not separate")
        return SandboxStatus(True, "namespaces + seccomp")

    # ------------------------------------------------------------ FN-PLAT-03
    def system_checks(self) -> tuple[CheckResult, ...]:
        out: list[CheckResult] = []
        if self._snap:
            detail = "snap confinement (the Snap Store allows no engine sandbox)"
            out.append(CheckResult("sandbox support", True, detail, "sandbox"))
        else:
            userns = _read(f"{self._proc}/sys/kernel/unprivileged_userns_clone")
            restrict = _read(f"{self._proc}/sys/kernel/apparmor_restrict_unprivileged_userns")
            ns_ok = (userns is None or userns.strip() == "1") and (restrict is None or restrict.strip() == "0")
            out.append(CheckResult("sandbox support", ns_ok,
                                   "unprivileged user namespaces available" if ns_ok
                                   else "user namespaces are restricted (install the AppArmor profile)",
                                   "sandbox"))  # fmt: skip
        d = self.display()
        out.append(CheckResult("display", d != "other", d, "display"))
        caps = self.capabilities()
        out.append(CheckResult("screen sharing", caps.screenshare,
                               "available (X11)" if caps.screenshare else "not available on this display (X11 only)",
                               "screen-sharing"))  # fmt: skip
        fido = any(os.path.exists(os.path.join(d_, r)) for d_ in UDEV_DIRS for r in FIDO_RULES)
        out.append(CheckResult("security keys", fido,
                               "udev rules for security keys found" if fido else "no udev rules for security keys",
                               "security-keys"))  # fmt: skip
        try:
            ver = self._engine_version()
            parts = tuple(int(x) for x in ver.split(".")[:2])
            ok = parts >= MIN_QT
        except Exception:
            ver, ok = "unknown", False
        out.append(CheckResult("Qt WebEngine", ok, ver, "qt-version"))
        try:
            notif = bool(self._notify_ok())
        except Exception:
            notif = False
        out.append(CheckResult("notifications", notif, "desktop notifications" if notif else "not available",
                               "notifications"))  # fmt: skip
        for plug, name in SNAP_ACCESS.items() if self._snap else ():
            state = self._connected(plug)
            if state is None:
                detail = "unknown: snapd did not answer"
            else:
                fix = f"turn on “{SNAP_SWITCH[plug]}” in Settings › Apps › M365 Linux, or run {snap_command((plug,))}"
                detail = "on" if state else f"off: {fix}"
            out.append(CheckResult(f"snap: {name}", state is True, detail, "snap"))
        return tuple(out)

    # ------------------------------------------------------------ FN-PLAT-04
    def _autostart_file(self) -> str:
        base = self._env.get("XDG_CONFIG_HOME") or os.path.join(self._env.get("HOME", ""), ".config")
        return os.path.join(base, "autostart", "m365linux.desktop")

    def set_autostart(self, on: bool) -> bool:
        path = self._autostart_file()
        try:
            if not on:
                if os.path.lexists(path):
                    os.unlink(path)
                return True
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.islink(path):
                return False
            text = (
                "[Desktop Entry]\nType=Application\nName=M365Linux\n"
                f"Exec={self._exec}\nX-GNOME-Autostart-enabled=true\n"
                "X-GNOME-Autostart-Delay=10\n"  # started with the shell, the web view stayed blank
            )
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            return True
        except OSError:
            return False
