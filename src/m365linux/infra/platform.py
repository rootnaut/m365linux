"""MOD-PLAT — Linux platform facts and checks (FN-PLAT-01…04); PlatformPort (P-10).

Reads ``/proc`` and environment only. Everything unknown fails closed: the sandbox is "missing" unless
every check passes [Verified method: SPIKE-001 E9 — separate user/PID/network namespaces + seccomp 2].
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping

from m365linux.app.types import CheckResult, PlatformCaps, SandboxStatus

UDEV_DIRS = ("/usr/lib/udev/rules.d", "/lib/udev/rules.d", "/etc/udev/rules.d")
FIDO_RULES = ("60-fido-id.rules", "70-u2f.rules", "70-uaccess.rules")
MIN_QT = (6, 12)


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read(64 * 1024)
    except OSError:
        return None


class LinuxPlatform:
    def __init__(
        self,
        env: Mapping[str, str],
        platform_name: Callable[[], str],
        engine_version: Callable[[], str],
        notifications_available: Callable[[], bool],
        autostart_exec: str,
        proc: str = "/proc",
    ) -> None:
        self._env = env
        self._platform_name = platform_name
        self._engine_version = engine_version
        self._notify_ok = notifications_available
        self._exec = autostart_exec
        self._proc = proc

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
        if d == "x11":
            return PlatformCaps(d, screenshare=True)
        reason = "wayland" if d == "wayland" else "unknown_display"
        return PlatformCaps(d, screenshare=False, screenshare_reason=reason)  # ADR-0015: X11 only in v1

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
        for kind in ("pid", "net"):
            mine, theirs = self._ns("self", kind), self._ns(pid, kind)
            if mine is None or theirs is None or mine == theirs:
                return SandboxStatus(False, f"{kind} namespace not separate")
        return SandboxStatus(True, "namespaces + seccomp")

    # ------------------------------------------------------------ FN-PLAT-03
    def system_checks(self) -> tuple[CheckResult, ...]:
        out: list[CheckResult] = []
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
