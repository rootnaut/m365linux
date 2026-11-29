"""MOD-PERM — permission policy (FN-PERM-01…04), with D-068 B4 (hidden pages, session denials)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from m365linux.domain import catalogue as cat
from m365linux.domain.audev import intent
from m365linux.domain.types import (
    AuditIntent,
    AuditType,
    InvalidUrl,
    NormalizedUrl,
    Origin,
    PermDecisionKind,
    PermissionRequest,
    PermissionType,
    PermResult,
    RememberedPermissions,
    ServiceId,
)
from m365linux.domain.url import is_secure_default, parse_origin

MAX_SESSION_DENIALS = 2
_REMEMBERABLE = frozenset({PermissionType.MIC, PermissionType.CAMERA})
_NOTIFY_SERVICES = frozenset({ServiceId.TEAMS, ServiceId.OUTLOOK})

SessionDenials = Mapping[tuple[Origin, PermissionType], int]


def _origin_url(o: Origin) -> NormalizedUrl:
    return NormalizedUrl(o.scheme, o.host, o.port, "/")


def _deny(req: PermissionRequest, svc: ServiceId | None) -> PermResult:
    return PermResult(
        PermDecisionKind.DENY,
        audit=(intent(AuditType.PERM_DENIED, svc, _origin_url(req.origin), req.ptype),),
    )


def _grant(req: PermissionRequest, svc: ServiceId) -> PermResult:
    return PermResult(
        PermDecisionKind.GRANT,
        audit=(intent(AuditType.PERM_GRANTED, svc, _origin_url(req.origin), req.ptype),),
    )


def _remembered(req: PermissionRequest, remembered: RememberedPermissions) -> bool | None:
    for origin, ptype, granted in remembered.entries:
        if origin == req.origin and ptype is req.ptype:
            return granted
    return None


def decide_permission(
    req: PermissionRequest,
    remembered: RememberedPermissions,
    session_denials: SessionDenials | None = None,
) -> PermResult:
    """FN-PERM-01. Never raises; errors → DENY."""
    try:
        return _decide(req, remembered, session_denials or {})
    except Exception:
        return PermResult(PermDecisionKind.DENY)


def _decide(req: PermissionRequest, remembered: RememberedPermissions, denials: SessionDenials) -> PermResult:
    if not is_secure_default(req.origin):
        return _deny(req, None)
    svc = cat.service_for_origin(req.origin)
    if svc is None:
        return _deny(req, None)
    if req.ptype is PermissionType.NOTIFICATIONS:
        # Automatic grant, no question; Teams/Outlook keep notifying while hidden (D-020, D-021).
        return _grant(req, svc) if svc in _NOTIFY_SERVICES else _deny(req, svc)
    if svc is not ServiceId.TEAMS or req.ptype not in (_REMEMBERABLE | {PermissionType.SCREEN}):
        return _deny(req, svc)  # clipboard, idle, geolocation, other, non-Teams media
    stored = _remembered(req, remembered) if req.ptype in _REMEMBERABLE else None
    if stored is not None:
        return _grant(req, svc) if stored else _deny(req, svc)
    if req.hidden:  # D-068 B4: hidden pages never ask
        return _deny(req, svc)
    if denials.get((req.origin, req.ptype), 0) >= MAX_SESSION_DENIALS:  # D-068 B4
        return _deny(req, svc)
    return PermResult(PermDecisionKind.ASK, may_remember=req.ptype in _REMEMBERABLE)


def record_answer(
    req: PermissionRequest,
    granted: bool,
    remember: bool,
    remembered: RememberedPermissions,
) -> tuple[RememberedPermissions, tuple[AuditIntent, ...]]:
    """FN-PERM-02: only Teams mic/camera are stored; screen sharing never."""
    svc = cat.service_for_origin(req.origin)
    etype = AuditType.PERM_GRANTED if granted else AuditType.PERM_DENIED
    audit = (intent(etype, svc, _origin_url(req.origin), req.ptype),)
    if not (remember and svc is ServiceId.TEAMS and req.ptype in _REMEMBERABLE and is_secure_default(req.origin)):
        return remembered, audit
    kept = {e for e in remembered.entries if not (e[0] == req.origin and e[1] is req.ptype)}
    kept.add((req.origin, req.ptype, granted))
    return RememberedPermissions(frozenset(kept)), audit


def record_session_denial(denials: SessionDenials, req: PermissionRequest) -> dict[tuple[Origin, PermissionType], int]:
    """D-068 B4: count denials (incl. dismissed dialogs) per origin + type for this session."""
    out = dict(denials)
    out[(req.origin, req.ptype)] = out.get((req.origin, req.ptype), 0) + 1
    return out


def revoke(
    origin: Origin, ptype: PermissionType, remembered: RememberedPermissions
) -> tuple[RememberedPermissions, tuple[AuditIntent, ...]]:
    """FN-PERM-03."""
    kept = frozenset(e for e in remembered.entries if not (e[0] == origin and e[1] is ptype))
    if kept == remembered.entries:
        return remembered, ()
    svc = cat.service_for_origin(origin)
    return RememberedPermissions(kept), (intent(AuditType.PERM_REVOKED, svc, _origin_url(origin), ptype),)


def validate_remembered(raw: Iterable[object]) -> RememberedPermissions:
    """FN-PERM-04 [helper]: untrusted stored entries; anything not allowed is dropped."""
    kept: set[tuple[Origin, PermissionType, bool]] = set()
    try:
        items = list(raw)
    except Exception:
        return RememberedPermissions()
    for item in items:
        entry = _parse_entry(item)
        if entry is not None and entry[1] in _REMEMBERABLE and entry[0] in cat.permission_origins(ServiceId.TEAMS):
            kept.add(entry)
    return RememberedPermissions(frozenset(kept))


def _parse_entry(item: object) -> tuple[Origin, PermissionType, bool] | None:
    if not isinstance(item, (tuple, list)) or len(item) != 3:
        return None
    origin_s, ptype_s, granted = item[0], item[1], item[2]
    if not isinstance(granted, bool) or not isinstance(origin_s, str) or not isinstance(ptype_s, str):
        return None
    try:
        return parse_origin(origin_s), PermissionType(ptype_s), granted
    except (ValueError, InvalidUrl):
        return None


def serialise_remembered(r: RememberedPermissions) -> list[tuple[str, str, bool]]:
    return sorted((str(o), p.value, g) for o, p, g in r.entries)
