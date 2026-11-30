"""MOD-CLI — terminal output for ``--check`` (FN-CLI-01). No secrets are ever printed."""

from __future__ import annotations

import os
import sys
from typing import TextIO

from m365linux.app.types import CheckResult
from m365linux.domain.audev import redact_text


class CliReport:
    """ReportPort (P-12)."""

    def __init__(self, out: TextIO | None = None, home_dirs: tuple[str, ...] = ()) -> None:
        self._out = out or sys.stdout
        self._home = home_dirs or (os.path.expanduser("~"),)

    def line(self, r: CheckResult) -> None:
        mark = " OK " if r.ok else "FAIL"
        text = f"[{mark}] {r.name}: {redact_text(r.detail, self._home, None).text}"
        if not r.ok and r.fix_anchor:
            text += f"  (see setup guide: #{r.fix_anchor})"
        print(text, file=self._out)

    def finish(self, ok: bool) -> int:
        print("All checks passed." if ok else "Some checks failed.", file=self._out)
        return 0 if ok else 1
