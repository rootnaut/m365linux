"""MOD-BOOT — bootstrap guard, Phase 1 of start-up (03 §5.2). Standard library + MOD-PATHS only.

Runs before Qt is imported. Every step fails closed: the caller gets a ``BootResult`` and MOD-MAIN
decides what to show; this module never imports or calls other layers.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import re
import resource
import shutil
import stat
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum

from m365linux.domain.paths import app_paths, wipe_list
from m365linux.domain.types import AppPaths

ALLOWED_ARGS = frozenset({"--check", "--version", "--trace"})
ENV_ALLOW_EXACT = frozenset({
    "HOME", "USER", "LOGNAME", "PATH", "LANG", "LANGUAGE", "TZ", "DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS", "QT_QPA_PLATFORM", "http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY",
    "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
})  # fmt: skip
ENV_ALLOW_PREFIX = ("LC_", "XDG_")
QPA_VALUES = frozenset({"xcb", "wayland"})
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
LOCK_WAIT_S = 5.0


class Mode(Enum):
    NORMAL = "normal"
    TRACE = "trace"  # normal + navigation trace on stderr (SPIKE-001 round 2, D-089)
    CHECK = "check"
    VERSION = "version"


class Refusal(Enum):
    ROOT = "running_as_root"
    BAD_ARGS = "unknown_arguments"
    NO_HOME = "home_missing"
    BAD_RUNTIME_DIR = "runtime_dir_unsafe"
    ALREADY_RUNNING = "already_running"
    DIRS = "cannot_create_private_dirs"


class WipeStatus(Enum):
    NONE = "none"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class BootResult:
    mode: Mode
    refusal: Refusal | None = None
    removed_env_names: tuple[str, ...] = ()
    wipe_status: WipeStatus = WipeStatus.NONE
    paths: AppPaths | None = None
    lock_fd: int | None = field(default=None, compare=False)
    open_url: str | None = None  # a Teams link to open (D-101)


# ---------------------------------------------------------------- FN-BOOT-01 root
def is_root(euid: int | None = None) -> bool:
    return (os.geteuid() if euid is None else euid) == 0


# ---------------------------------------------------------------- FN-BOOT-02 core dumps
def disable_core_dumps() -> bool:
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        return True
    except (ValueError, OSError):
        return False


# ---------------------------------------------------------------- FN-BOOT-03 argv
def link_argument(argv: Sequence[str]) -> str | None:
    """A single Teams link (from a meeting invite) — only its shape is checked here; the core validates it."""
    args = list(argv[1:])
    if len(args) != 1:
        return None
    a = args[0]
    ok = len(a) <= 2048 and a.isprintable() and " " not in a
    # Which hosts count as Teams is the catalogue's job (architecture rule); here only the shape.
    return a if ok and a.startswith(("msteams:", "https://")) else None


def parse_args(argv: Sequence[str]) -> Mode | None:
    args = list(argv[1:])
    if link_argument(argv) is not None:
        return Mode.NORMAL
    if any(a not in ALLOWED_ARGS for a in args) or len(args) > 1:
        return None
    if args == ["--check"]:
        return Mode.CHECK
    if args == ["--version"]:
        return Mode.VERSION
    if args == ["--trace"]:
        return Mode.TRACE
    return Mode.NORMAL


# ---------------------------------------------------------------- FN-BOOT-04 environment
def snap_root(env: Mapping[str, str], code_path: str = __file__) -> str | None:
    """$SNAP, but only when this code really runs from it (a stray SNAP variable outside a snap is ignored)."""
    root = env.get("SNAP", "")
    if not root.startswith("/"):
        return None
    real = os.path.realpath(root)
    return real if real != "/" and os.path.realpath(code_path).startswith(real + "/") else None


# snapd's own host graphics-driver folders (NVIDIA), which the snap launcher puts first in the library path: owned by
# root and read-only to the snap. Exact folders only.
SNAPD_HOST_LIBS = frozenset({"/var/lib/snapd/lib/gl", "/var/lib/snapd/lib/gl32", "/var/lib/snapd/lib/vulkan"})


def _inside_snap(value: str, root: str) -> str | None:
    """A path list whose every entry lies in the read-only snap (or is one of snapd's host driver folders): kept
    with empty entries dropped (an empty LD_LIBRARY_PATH entry means "the current folder"). Anything else: None."""
    parts = [p for p in value.split(":") if p]

    def safe(p: str) -> bool:
        real = os.path.realpath(p)
        return real == root or real.startswith(root + "/") or real in SNAPD_HOST_LIBS

    ok = parts and all(safe(p) for p in parts)
    return ":".join(parts) if ok else None


def _own_sound_server(value: str) -> str | None:
    """PULSE_SERVER as the snap launcher sets it: kept only as the user's own socket, never a network server."""
    real = os.path.realpath(value.removeprefix("unix:")) if value.startswith("unix:/") else ""
    return "unix:" + real if real == f"/run/user/{os.getuid()}/pulse/native" else None


def filter_environment(env: Mapping[str, str], snap: str | None = None) -> tuple[dict[str, str], tuple[str, ...]]:
    """Return (kept, removed names). Values are never returned for removed names.

    In a snap, the launcher's library, GPU and font paths are kept when they point only into the
    read-only snap: the engine's helper processes need them, and nobody can write there."""
    kept: dict[str, str] = {}
    removed: list[str] = []
    for name, value in env.items():
        allowed = name in ENV_ALLOW_EXACT or name.startswith(ENV_ALLOW_PREFIX)
        # snapctl tells snapd which snap asks with it; 'snapctl is-connected' fails without it (ADR-0019).
        allowed = allowed or (snap is not None and name == "SNAP_COOKIE")
        # The snap's runtime folder is its own: the engine finds the desktop's sound server only by PULSE_SERVER.
        if snap is not None and name == "PULSE_SERVER" and (server := _own_sound_server(value)):
            kept[name] = server
            continue
        if not allowed and snap is not None and _ENV_NAME.match(name) and "\x00" not in value:
            inside = _inside_snap(value, snap)
            if inside is not None:
                kept[name] = inside
                continue
        if allowed and name == "QT_QPA_PLATFORM" and value not in QPA_VALUES:
            allowed = False
        if allowed and ("\x00" in value or len(value) > 4096):
            allowed = False
        if allowed:
            kept[name] = value
        else:
            removed.append(name if _ENV_NAME.match(name) else "<invalid-name>")
    return kept, tuple(sorted(removed))


def apply_environment(kept: Mapping[str, str]) -> None:
    for name in list(os.environ):
        if name not in kept:
            del os.environ[name]
    os.environ.update(kept)


# ---------------------------------------------------------------- FN-BOOT-05 dirs
def runtime_dir_safe(path: str, uid: int | None = None) -> bool:
    """XDG_RUNTIME_DIR must be a real directory owned by us with mode 0700 (BS-10)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    uid = os.getuid() if uid is None else uid
    return stat.S_ISDIR(st.st_mode) and st.st_uid == uid and stat.S_IMODE(st.st_mode) & 0o077 == 0


LEGACY_APP_ID = "m365ws"  # name before D-085


def migrate_legacy_dirs(env: Mapping[str, str], paths: AppPaths, uid: int | None = None) -> tuple[str, ...]:
    """Rename the pre-D-085 folders once. Only real directories owned by us, never symlinks, never over
    an existing new folder. Returns the folders moved; any problem leaves the old folder untouched."""
    me = os.getuid() if uid is None else uid
    try:
        old = app_paths(env, LEGACY_APP_ID)
    except ValueError:
        return ()
    moved: list[str] = []
    for src, dst in ((old.data, paths.data), (old.config, paths.config), (old.cache, paths.cache),
                     (old.state, paths.state)):  # fmt: skip
        try:
            if os.path.lexists(dst):
                continue
            st = os.lstat(src)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != me:
                continue
            os.rename(src, dst)
            moved.append(dst)
        except OSError:
            continue
    return tuple(moved)


def make_private_dirs(paths: AppPaths) -> bool:
    os.umask(0o077)
    for d in (paths.data, paths.config, paths.cache, paths.state, paths.runtime, paths.profile,
              paths.staging, paths.audit_dir, paths.crash_dir):  # fmt: skip
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
            st = os.lstat(d)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                return False
            if stat.S_IMODE(st.st_mode) != 0o700:
                os.chmod(d, 0o700)
        except OSError:
            return False
    return True


# ---------------------------------------------------------------- FN-BOOT-06 single instance
def acquire_lock(lock_file: str, wait_s: float = LOCK_WAIT_S, sleep=time.sleep, clock=time.monotonic) -> int | None:  # type: ignore[no-untyped-def]
    """Exclusive flock; waits (bounded) for a previous process that is restarting."""
    try:
        fd = os.open(lock_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError:
        return None
    deadline = clock() + wait_s
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES) or clock() >= deadline:
                os.close(fd)
                return None
            sleep(0.1)


# ---------------------------------------------------------------- FN-BOOT-07 pending wipe
def _remove(path: str) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(path)  # never follows symlinks inside the tree
    else:
        os.unlink(path)  # files and symlinks themselves (target untouched)


def run_pending_wipe(paths: AppPaths) -> WipeStatus:
    if not os.path.lexists(paths.wipe_marker):
        return WipeStatus.NONE
    try:
        for p in wipe_list(paths):
            _remove(p)
        if any(os.path.lexists(p) for p in wipe_list(paths)):
            return WipeStatus.FAILED
        os.unlink(paths.wipe_marker)
    except OSError:
        return WipeStatus.FAILED
    return WipeStatus.DONE


# ---------------------------------------------------------------- FN-BOOT run
def run(argv: Sequence[str], env: Mapping[str, str] | None = None, *, euid: int | None = None) -> BootResult:
    """Phase 1. Order matters: root → core dumps → argv → env → dirs → lock → wipe."""
    if is_root(euid):
        return BootResult(Mode.NORMAL, Refusal.ROOT)
    disable_core_dumps()
    mode = parse_args(argv)
    if mode is None:
        return BootResult(Mode.NORMAL, Refusal.BAD_ARGS)
    if mode is Mode.VERSION:
        return BootResult(mode)
    source = os.environ if env is None else env
    kept, removed = filter_environment(source, snap_root(source))
    if env is None:
        apply_environment(kept)
    try:
        paths = app_paths(kept)
    except ValueError:
        return BootResult(mode, Refusal.NO_HOME, removed)
    rt = kept.get("XDG_RUNTIME_DIR")
    if rt and not runtime_dir_safe(rt):
        return BootResult(mode, Refusal.BAD_RUNTIME_DIR, removed, paths=paths)
    migrate_legacy_dirs(kept, paths)
    if not make_private_dirs(paths):
        return BootResult(mode, Refusal.DIRS, removed, paths=paths)
    link = link_argument(argv)
    fd = acquire_lock(paths.lock_file)
    if fd is None:
        return BootResult(mode, Refusal.ALREADY_RUNNING, removed, paths=paths, open_url=link)
    # Only the instance holding the lock clears staging: a second launch must not touch the running app's
    # downloads (security review 2026-11-30). Download folders are named by Qt's download number, which
    # restarts at 1 every run [Verified]: leftovers would fail the fresh-folder check.
    with contextlib.suppress(OSError):
        _remove(paths.staging)
    make_private_dirs(paths)  # recreate staging with 0700
    wipe = run_pending_wipe(paths)
    if wipe is WipeStatus.DONE:
        make_private_dirs(paths)  # recreate the (now empty) profile and staging dirs with 0700
    return BootResult(mode, None, removed, wipe, paths, fd, open_url=link)
