"""Small helpers shared by L3 modules: audit stamping and the profile-state format."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping

from m365linux.app.ports import AuditPort, ClockPort
from m365linux.app.types import ProfileState
from m365linux.domain.audev import stamp
from m365linux.domain.perm import serialise_remembered, validate_remembered
from m365linux.domain.tenant import validate_org_hosts
from m365linux.domain.types import AuditIntent, OrgHosts

log = logging.getLogger(__name__)


def write_audit(
    audit: AuditPort,
    clock: ClockPort,
    intents: Iterable[AuditIntent],
    org: OrgHosts | None = None,
) -> None:
    """Stamp and write audit intents; a failing audit store never breaks the caller."""
    hidden = frozenset({org.site_host, org.my_host}) if org else frozenset()
    try:
        now = clock.now_utc()
    except Exception:
        log.warning("clock failed; audit skipped")
        return
    for it in intents:
        try:
            audit.write(stamp(it, now, hidden))
        except Exception:
            log.warning("audit write failed")


# Profile-state format shared with MOD-CFG (``profile-state.ini``). Keys are fixed; values untrusted.
PROFILE_KEYS = ("org_site", "org_my", "remembered", "personal", "snap_notice")


def profile_from_raw(raw: Mapping[str, object]) -> tuple[ProfileState, int]:
    """Validate a loaded profile state. Returns the state and the number of dropped values."""
    dropped = 0
    org = None
    if "org_site" in raw or "org_my" in raw:
        org = validate_org_hosts(raw.get("org_site"), raw.get("org_my"))
        dropped += org is None
    entries = raw.get("remembered", [])
    items = list(entries) if isinstance(entries, (list, tuple)) else []
    if not isinstance(entries, (list, tuple)):
        dropped += 1
    remembered = validate_remembered(items)
    dropped += len(items) - len(remembered.entries)
    return ProfileState(org, remembered, raw.get("personal") is True, raw.get("snap_notice") is True), dropped


def profile_to_raw(p: ProfileState) -> dict[str, object]:
    out: dict[str, object] = {"remembered": serialise_remembered(p.remembered)}
    if p.org is not None:
        out["org_site"] = p.org.site_host
        out["org_my"] = p.org.my_host
    if p.personal:
        out["personal"] = True
    if p.snap_notice_shown:
        out["snap_notice"] = True
    return out
