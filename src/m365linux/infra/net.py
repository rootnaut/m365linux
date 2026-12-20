"""MOD-NET — HTTPS client for the opt-in update check and the snap's opt-in codec download (FN-NET-01).

Standard library only; certificate verified; no redirects; no cookies; fixed User-Agent; size and time
limits. Never uses the engine profile. Every failure is a ``NetError``.
"""

from __future__ import annotations

import ssl
import urllib.request
from urllib.parse import urlsplit

from m365linux.app.ports import NetError

USER_AGENT = "m365linux"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise NetError("redirect refused")


class HttpsClient:
    """NetPort (P-11)."""

    def __init__(self) -> None:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            _NoRedirect(),
            urllib.request.ProxyHandler({}),
        )

    def get_text(self, url: str, max_bytes: int, timeout_s: float) -> str:
        try:
            return self.get_bytes(url, max_bytes, timeout_s, "text/plain").decode("utf-8")
        except UnicodeDecodeError as e:
            raise NetError("not text") from e

    def get_bytes(self, url: str, max_bytes: int, timeout_s: float, accept: str = "*/*") -> bytes:
        if urlsplit(url).scheme != "https":
            raise NetError("https only")
        req = urllib.request.Request(  # noqa: S310 — scheme checked above: https only
            url, headers={"User-Agent": USER_AGENT, "Accept": accept}
        )
        try:
            with self._opener.open(req, timeout=timeout_s) as resp:
                if resp.status != 200:
                    raise NetError("status")
                data = resp.read(max_bytes + 1)
        except NetError:
            raise
        except Exception as e:
            raise NetError("request failed") from e
        if len(data) > max_bytes:
            raise NetError("too large")
        return bytes(data)
