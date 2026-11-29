"""MOD-AUDEV — audit events and redaction (FN-AUD-01…05)."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from m365linux.domain.types import (
    AuditEvent,
    AuditIntent,
    AuditType,
    NormalizedUrl,
    PermissionType,
    RedactedText,
    ServiceId,
)

_PERMISSION_EVENTS = frozenset({AuditType.PERM_GRANTED, AuditType.PERM_DENIED, AuditType.PERM_REVOKED})


def intent(
    etype: AuditType,
    service: ServiceId | None,
    url: NormalizedUrl | None,
    detail: PermissionType | None = None,
) -> AuditIntent:
    """FN-AUD-01: keeps scheme and host only."""
    if detail is not None and etype not in _PERMISSION_EVENTS:
        raise ValueError("detail_only_for_permission_events")
    return AuditIntent(
        etype=etype,
        service=service,
        scheme=url.scheme if url else None,
        host=(url.host or None) if url else None,
        detail=detail,
    )


def stamp(it: AuditIntent, now_utc: datetime, hidden_hosts: frozenset[str] = frozenset()) -> AuditEvent:
    """FN-AUD-02. ``hidden_hosts`` (the organisation's own hosts) are recorded as ``<org>``."""
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("naive_datetime")
    host = "<org>" if it.host is not None and it.host in hidden_hosts else it.host
    return AuditEvent(it.etype, it.service, it.scheme, host, it.detail, now_utc.isoformat())


_HOME_TAIL_RE = re.compile(r"~/[^\s'\"),:]+")
_DROP = frozenset({"Cc", "Cf", "Zl", "Zp"})


def _clean_field(value: str) -> str:
    return "".join(c for c in value if unicodedata.category(c) not in _DROP)[:255]


def to_record(event: AuditEvent) -> dict[str, str]:
    """FN-AUD-03: flat, escaped record for the JSON-lines writer."""
    raw = {
        "time": event.time_utc,
        "type": event.etype.name,
        "service": event.service.value if event.service else "",
        "scheme": event.scheme or "",
        "host": event.host or "",
        "detail": event.detail.value if event.detail else "",
    }
    return {k: _clean_field(v) for k, v in raw.items()}


_URL_RE = re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.\-]{1,15}):(//)?([^\s/?#'\"<>]*)[^\s'\"<>]*")
_HOSTPATH_RE = re.compile(r"\b((?:[a-zA-Z0-9\-]+\.)+[a-zA-Z]{2,63})(/[^\s'\"<>]*)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_GUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_TOKEN_RE = re.compile(r"[A-Za-z0-9+/_\-]{20,}={0,2}(?:\.[A-Za-z0-9+/_\-]{2,}={0,2})*")


def _url_sub(m: re.Match[str]) -> str:
    scheme, slashes, authority = m.group(1).lower(), m.group(2), m.group(3)
    if scheme in ("mailto",):
        return "<email>"
    if not slashes:
        return m.group(0) if scheme not in ("file", "data", "blob", "javascript") else f"<url:{scheme}>"
    host = authority.rsplit("@", 1)[-1].split(":", 1)[0]
    return f"<url:{host}>" if host else f"<url:{scheme}>"


def redact_text(text: str, home_dirs: tuple[str, ...], runtime_dir: str | None) -> RedactedText:
    """FN-AUD-04: pattern-based redaction of untrusted text (crash records, error details)."""
    out = text
    if runtime_dir:
        out = out.replace(runtime_dir.rstrip("/"), "<runtime>")
    for home in sorted({h.rstrip("/") for h in home_dirs if h and h != "/"}, key=len, reverse=True):
        out = out.replace(home, "~")
    # File names under the home directory are personal data: keep only that it was under ~.
    out = _HOME_TAIL_RE.sub("~/<path>", out)
    out = _URL_RE.sub(_url_sub, out)
    out = _EMAIL_RE.sub("<email>", out)
    out = _HOSTPATH_RE.sub(lambda m: f"<url:{m.group(1).lower()}>", out)
    out = _GUID_RE.sub("<guid>", out)
    out = _TOKEN_RE.sub(lambda m: m.group(0) if _looks_like_word_path(m.group(0)) else "<redacted>", out)
    return RedactedText(out)


_WORD_RE = re.compile(r"^[a-z]+(?:_[a-z]+)+$")


def _looks_like_word_path(s: str) -> bool:
    """Keep snake_case identifiers (``navigation_policy_module``) readable; everything else is redacted."""
    return bool(_WORD_RE.match(s))


def crash_summary(text: RedactedText, app_version: str, max_len: int = 1500) -> str:
    """FN-AUD-05: one line — version, exception type, last frame."""
    if not isinstance(text, RedactedText):
        raise TypeError("redacted_text_required")
    if not 200 <= max_len <= 1500:
        raise ValueError("max_len_out_of_range")
    lines = [ln.strip() for ln in text.text.splitlines() if ln.strip()]
    exc = lines[-1] if lines else "unknown error"
    frame = next((ln for ln in reversed(lines) if ln.startswith("File ")), "")
    summary = f"m365linux {app_version}: {exc}" + (f" at {frame}" if frame else "")
    summary = "".join(c for c in summary if unicodedata.category(c) not in _DROP)
    return summary[:max_len]
