"""MOD-CFG — stores (FN-CFG-01…05): StorePort (P-06), FilePort (P-15), CrashStorePort (P-17).

Files are ``.ini`` via QSettings (ADR-0007). Every value is stored as JSON text so types survive the
round trip; all validation happens in the core (``validate_settings`` / ``profile_from_raw``), so a
corrupted or hand-edited file can only ever produce secure defaults (fail closed).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import stat
import time
from collections.abc import Mapping

from PySide6.QtCore import QSettings

from m365linux.app.common import PROFILE_KEYS, profile_to_raw
from m365linux.app.types import ProfileState
from m365linux.domain import workspace as ws_domain
from m365linux.domain.types import Settings

log = logging.getLogger(__name__)

SETTINGS_KEYS = ("visible", "suspend_delay_s", "notifications", "office_in_app", "autostart",
                 "start_minimised", "update_opt_in", "tab_bar")  # fmt: skip
_MAX_VALUE_CHARS = 64 * 1024


def _private(path: str) -> None:
    try:
        os.chmod(path, 0o600, follow_symlinks=False)
    except (OSError, NotImplementedError):
        log.warning("could not restrict file mode")


class IniStore:
    """StorePort over two QSettings ini files (settings + profile state)."""

    def __init__(self, settings_file: str, profile_state_file: str) -> None:
        self._settings_file = settings_file
        self._profile_file = profile_state_file

    # -- generic
    @staticmethod
    def _read(path: str, keys: tuple[str, ...]) -> dict[str, object]:
        if not os.path.isfile(path) or os.path.islink(path):
            return {}
        q = QSettings(path, QSettings.Format.IniFormat)
        out: dict[str, object] = {}
        for k in keys:
            v = q.value(k)
            if not isinstance(v, str) or len(v) > _MAX_VALUE_CHARS:
                continue
            try:
                out[k] = json.loads(v)
            except ValueError:
                out[k] = object()  # present but invalid: counted as dropped by the validators
        return out

    @staticmethod
    def _write(path: str, values: Mapping[str, object], keys: tuple[str, ...]) -> None:
        if os.path.islink(path):
            raise OSError("refusing to write through a symlink")
        q = QSettings(path, QSettings.Format.IniFormat)
        q.clear()
        for k in keys:
            if k in values:
                q.setValue(k, json.dumps(values[k], separators=(",", ":")))
        q.sync()
        if q.status() is not QSettings.Status.NoError:
            raise OSError("settings write failed")
        _private(path)

    # -- StorePort
    def load_settings(self) -> Mapping[str, object]:
        return self._read(self._settings_file, SETTINGS_KEYS)

    def save_settings(self, s: Settings) -> None:
        self._write(self._settings_file, ws_domain.settings_to_raw(s), SETTINGS_KEYS)

    def load_profile_state(self) -> Mapping[str, object]:
        return self._read(self._profile_file, PROFILE_KEYS)

    def save_profile_state(self, p: ProfileState) -> None:
        self._write(self._profile_file, profile_to_raw(p), PROFILE_KEYS)


class LocalFiles:
    """FilePort: the only file operations the application may ask for."""

    def exists(self, p: str) -> bool:
        return os.path.lexists(p)

    def is_symlink(self, p: str) -> bool:
        return os.path.islink(p)

    def realpath(self, p: str) -> str:
        return os.path.realpath(p)

    def move_staged(self, src: str, dst: str, overwrite: bool) -> bool:
        try:
            st = os.lstat(src)
            if not stat.S_ISREG(st.st_mode):
                return False
            if os.path.lexists(dst) and (not overwrite or os.path.islink(dst)):
                return False
            try:
                os.replace(src, dst) if overwrite else os.link(src, dst)
                if not overwrite:
                    os.unlink(src)
            except OSError as e:
                if e.errno != 18:  # EXDEV: different file systems → copy
                    raise
                shutil.copyfile(src, dst, follow_symlinks=False)
                os.unlink(src)
            return True
        except OSError:
            log.warning("moving download failed")
            return False

    def delete_file(self, p: str) -> None:
        if os.path.lexists(p):
            os.unlink(p)

    def write_marker(self, p: str) -> bool:
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, b"1\n")
                os.fsync(fd)
            finally:
                os.close(fd)
            return True
        except OSError:
            return False

    def has_marker(self, p: str) -> bool:
        return os.path.lexists(p)


class CrashStore:
    """CrashStorePort: plain-text crash records in the state directory (newest offered once)."""

    def __init__(self, crash_dir: str, clock_name: str = "crash") -> None:
        self._dir = crash_dir
        self._prefix = clock_name

    def _records(self) -> list[str]:
        try:
            names = [n for n in os.listdir(self._dir) if n.startswith(self._prefix) and n.endswith(".txt")]
        except OSError:
            return []
        return sorted(names)

    def write(self, text: str) -> None:
        os.makedirs(self._dir, mode=0o700, exist_ok=True)
        path = os.path.join(self._dir, f"{self._prefix}-{time.time_ns():020d}-{os.getpid()}.txt")  # sorts by time
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for old in self._records()[:-5]:  # keep the newest five
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(self._dir, old))

    def newest_unoffered(self) -> str | None:
        recs = self._records()
        if not recs:
            return None
        newest = os.path.join(self._dir, recs[-1])
        if os.path.lexists(newest + ".offered"):
            return None
        try:
            with open(newest, encoding="utf-8", errors="replace") as f:
                return f.read(64 * 1024)
        except OSError:
            return None

    def mark_offered(self) -> None:
        recs = self._records()
        if recs:
            fd = os.open(
                os.path.join(self._dir, recs[-1]) + ".offered", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
