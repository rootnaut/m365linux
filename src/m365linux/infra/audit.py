"""MOD-AUDIT — audit writer (FN-AUDIT-01…03): JSON lines, 0600, rotation 1 MB × 5 (D-080).

Events arrive already redacted by MOD-AUDEV (``stamp``). A write failure never blocks a decision:
it is reported once on stderr and the event is dropped.
"""

from __future__ import annotations

import json
import os
import sys

from m365linux.domain.types import AuditEvent

MAX_BYTES = 1024 * 1024
KEEP = 5
FILE_NAME = "audit.jsonl"


def event_to_json(ev: AuditEvent) -> str:
    return json.dumps(
        {
            "t": ev.time_utc,
            "type": ev.etype.name,
            "service": ev.service.value if ev.service else None,
            "scheme": ev.scheme,
            "host": ev.host,
            "detail": ev.detail.value if ev.detail else None,
        },
        separators=(",", ":"),
        ensure_ascii=True,
    )


class JsonlAudit:
    """AuditPort (P-07) plus read/clear for the log viewer."""

    def __init__(self, audit_dir: str) -> None:
        self._dir = audit_dir
        self._path = os.path.join(audit_dir, FILE_NAME)
        self._reported = False

    @property
    def path(self) -> str:
        return self._path

    def write(self, ev: AuditEvent) -> None:
        try:
            line = (event_to_json(ev) + "\n").encode("ascii")
            self._rotate_if_needed(len(line))
            fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        except Exception:
            if not self._reported:
                self._reported = True
                print("m365linux: the audit log could not be written", file=sys.stderr)

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = os.lstat(self._path).st_size
        except FileNotFoundError:
            return
        if size + incoming <= MAX_BYTES:
            return
        oldest = f"{self._path}.{KEEP - 1}"
        if os.path.lexists(oldest):
            os.unlink(oldest)
        for i in range(KEEP - 2, 0, -1):
            src = f"{self._path}.{i}"
            if os.path.lexists(src):
                os.replace(src, f"{self._path}.{i + 1}")
        os.replace(self._path, f"{self._path}.1")

    def read_lines(self, limit: int = 2000) -> list[str]:
        """FN-AUDIT-03: newest last, current file only."""
        try:
            with open(self._path, encoding="ascii", errors="replace") as f:
                return f.read().splitlines()[-limit:]
        except OSError:
            return []

    def clear(self) -> None:
        for i in range(KEEP):
            p = self._path if i == 0 else f"{self._path}.{i}"
            if os.path.lexists(p):
                os.unlink(p)
