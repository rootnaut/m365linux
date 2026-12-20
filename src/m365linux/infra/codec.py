"""Cisco's OpenH264 binary for the snap's H.264 engine (ADR-0020).

Teams shares a screen only in H.264. The snap ships no H.264 encoder: when the user turns it on in Settings,
the app downloads Cisco's own binary from Cisco, as Firefox does, and keeps it only if it is exactly the
pinned release. Turning it off deletes the file. The engine reads the file's path at start
(packaging/openh264-loader.c), so a change needs a restart.
"""

from __future__ import annotations

import bz2
import hashlib
import os
from collections.abc import Callable

from m365linux.app.ports import ClockPort, NetPort
from m365linux.app.services import in_background

URL = "https://ciscobinary.openh264.org/libopenh264-2.4.1-linux64.7.so.bz2"
PACKED_SHA256 = "ca413853d99d960ebcd5ae5b4c65a85bb2b5598e9042e64700a9f4b737ca3a3f"
SHA256 = "1392d21466bc638e68151b716d5b2086d54cd812afd43253f1adb5b6e0185f51"  # Cisco's MD5 checked too
MAX_BYTES = 4 * 1024 * 1024
ENV = "M365LINUX_OPENH264"


def ready(path: str) -> bool:
    """The file is Cisco's pinned release, unchanged."""
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError:
        return False
    return hashlib.sha256(data).hexdigest() == SHA256


class OpenH264:
    """Settings' switch for the codec."""

    def __init__(self, net: NetPort, clock: ClockPort, path: str) -> None:
        self._net = net
        self._clock = clock
        self.path = path

    def ready(self) -> bool:
        return ready(self.path)

    def install(self) -> bool:
        """Download, check and save Cisco's binary. Blocking; safe on any thread."""
        try:
            packed = self._net.get_bytes(URL, MAX_BYTES, 60.0)
            if hashlib.sha256(packed).hexdigest() != PACKED_SHA256:
                return False
            data = bz2.decompress(packed)  # hash pinned above: no surprise size
            if hashlib.sha256(data).hexdigest() != SHA256:
                return False
            os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
            part = self.path + ".part"
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(part, self.path)
            return True
        except Exception:
            return False

    def turn_on(self, done: Callable[[bool], None]) -> None:
        """Settings: download in the background; ``done(ok)`` runs on the UI thread."""
        in_background(self._clock, self.install, done)

    def turn_off(self) -> None:
        for p in (self.path, self.path + ".part"):
            if os.path.lexists(p):
                os.unlink(p)
