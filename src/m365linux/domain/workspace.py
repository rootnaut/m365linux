"""MOD-WS — workspace / service lifecycle state (FN-WS-01…07)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from m365linux.domain import catalogue as cat
from m365linux.domain.types import (
    LoadResult,
    ServiceId,
    ServiceSlot,
    Settings,
    UnknownService,
    Workspace,
    WsAction,
    WsActionKind,
)

MIN_DELAY_S = 60
MAX_DELAY_S = 3600
ORG_SERVICES = frozenset({ServiceId.ONEDRIVE, ServiceId.SHAREPOINT})


def _check_delay(d: int) -> None:
    if isinstance(d, bool) or not isinstance(d, int) or not MIN_DELAY_S <= d <= MAX_DELAY_S:
        raise ValueError("suspend_delay_out_of_range")


def _check(service: object) -> ServiceId:
    if not isinstance(service, ServiceId):
        raise UnknownService
    return service


def initial_workspace(visible: frozenset[ServiceId], suspend_delay_s: int, org_confirmed: bool) -> Workspace:
    """FN-WS-01."""
    _check_delay(suspend_delay_s)
    slots = {s: ServiceSlot(enabled=(s not in ORG_SERVICES or org_confirmed), visible=s in visible) for s in ServiceId}
    return Workspace(slots=slots, active=None, suspend_delay_s=suspend_delay_s, org_confirmed=org_confirmed)


def _with(ws: Workspace, changes: Mapping[ServiceId, ServiceSlot], **kw: object) -> Workspace:
    slots = dict(ws.slots)
    slots.update(changes)
    return replace(ws, slots=slots, **kw)  # type: ignore[arg-type]


def select_service(ws: Workspace, service: ServiceId, now: float) -> tuple[Workspace, tuple[WsAction, ...]]:
    """FN-WS-02."""
    service = _check(service)
    slot = ws.slots[service]
    if not slot.enabled:
        return ws, (WsAction(WsActionKind.OFFER_ORG, service),)
    if not slot.visible:
        return ws, ()
    changes: dict[ServiceId, ServiceSlot] = {}
    if ws.active is not None and ws.active is not service:
        changes[ws.active] = replace(ws.slots[ws.active], last_shown=now)
    actions: list[WsAction] = []
    if not slot.loaded:
        actions.append(WsAction(WsActionKind.LOAD, service))
    elif slot.discarded:
        actions.append(WsAction(WsActionKind.RESUME, service))
    actions.append(WsAction(WsActionKind.SHOW, service))
    changes[service] = replace(slot, loaded=True, discarded=False, last_shown=now)
    return _with(ws, changes, active=service), tuple(actions)


def tick(ws: Workspace, now: float) -> tuple[Workspace, tuple[WsAction, ...]]:
    """FN-WS-03: suspend services not shown for ``suspend_delay_s`` (view time only, D-024)."""
    changes: dict[ServiceId, ServiceSlot] = {}
    actions: list[WsAction] = []
    for s, slot in ws.slots.items():
        if (
            slot.loaded
            and not slot.discarded
            and s is not ws.active
            and cat.get_service(s).may_suspend
            and slot.last_shown is not None
            and now - slot.last_shown >= ws.suspend_delay_s
        ):
            changes[s] = replace(slot, discarded=True)
            actions += [WsAction(WsActionKind.SUSPEND, s), WsAction(WsActionKind.CLOSE_POPUPS, s)]
    return (_with(ws, changes), tuple(actions)) if changes else (ws, ())


def observe_load(ws: Workspace, service: ServiceId, result: LoadResult) -> tuple[Workspace, tuple[WsAction, ...]]:
    """FN-WS-04."""
    service = _check(service)
    slot = ws.slots[service]
    offline = result is LoadResult.NETWORK_ERROR
    actions = (WsAction(WsActionKind.SHOW_OFFLINE, service),) if offline else ()
    if slot.offline == offline:
        return ws, actions
    return _with(ws, {service: replace(slot, offline=offline)}), actions


def _next_active(ws: Workspace, exclude: frozenset[ServiceId]) -> ServiceId | None:
    for s in ServiceId:
        slot = ws.slots[s]
        if s not in exclude and slot.enabled and slot.visible:
            return s
    return None


def set_org_confirmed(ws: Workspace, confirmed: bool) -> tuple[Workspace, tuple[WsAction, ...]]:
    """FN-WS-05."""
    changes: dict[ServiceId, ServiceSlot] = {}
    actions: list[WsAction] = []
    for s in ORG_SERVICES:
        slot = ws.slots[s]
        if confirmed:
            changes[s] = replace(slot, enabled=True)
        else:
            if slot.loaded:
                actions += [WsAction(WsActionKind.UNLOAD, s), WsAction(WsActionKind.CLOSE_POPUPS, s)]
            changes[s] = replace(slot, enabled=False, loaded=False, discarded=False, offline=False)
    active = ws.active
    if not confirmed and active in ORG_SERVICES:
        active = _next_active(_with(ws, changes), ORG_SERVICES)
        if active is not None:
            actions.append(WsAction(WsActionKind.SHOW, active))
    return _with(ws, changes, org_confirmed=confirmed, active=active), tuple(actions)


def apply_settings(
    ws: Workspace, visible: frozenset[ServiceId], suspend_delay_s: int, *, now: float
) -> tuple[Workspace, tuple[WsAction, ...]]:
    """FN-WS-06: settings can hide services, never add any (FR-F10-03)."""
    _check_delay(suspend_delay_s)
    visible = frozenset(s for s in visible if isinstance(s, ServiceId))
    changes: dict[ServiceId, ServiceSlot] = {}
    actions: list[WsAction] = []
    for s, slot in ws.slots.items():
        vis = s in visible
        if vis != slot.visible:
            new = replace(slot, visible=vis)
            if not vis and slot.loaded:
                actions += [WsAction(WsActionKind.UNLOAD, s), WsAction(WsActionKind.CLOSE_POPUPS, s)]
                new = replace(new, loaded=False, discarded=False)
            changes[s] = new
    out = _with(ws, changes, suspend_delay_s=suspend_delay_s)
    active = out.active
    if active is not None and not out.slots[active].visible:
        active = _next_active(out, frozenset())
        if active is not None:
            out, more = select_service(replace(out, active=None), active, now)
            actions += list(more)
        else:
            out = replace(out, active=None)
    return out, tuple(actions)


_BOOL_FIELDS = ("notifications", "office_in_app", "autostart", "start_minimised", "keep_teams_active")


TAB_BAR_MODES = ("fixed", "autohide")  # D-086


def validate_settings(raw: object) -> tuple[Settings, tuple[str, ...]]:
    """FN-WS-07 [helper]: untrusted values → valid Settings + names of replaced/clamped fields."""
    d = Settings()
    replaced: list[str] = []
    if not isinstance(raw, Mapping):
        return d, ("all",)
    kw: dict[str, object] = {}

    vis = raw.get("visible", None)
    if vis is None:
        pass
    elif isinstance(vis, (list, tuple, set, frozenset)) and all(isinstance(v, str) for v in vis):
        known = {s.value: s for s in ServiceId}
        chosen = frozenset(known[v] for v in vis if v in known)
        if len(chosen) != len(set(vis)):
            replaced.append("visible")
        kw["visible"] = chosen
    else:
        replaced.append("visible")

    delay = raw.get("suspend_delay_s", None)
    if delay is not None:
        if isinstance(delay, bool) or not isinstance(delay, int):
            replaced.append("suspend_delay_s")
        else:
            clamped = min(MAX_DELAY_S, max(MIN_DELAY_S, delay))
            if clamped != delay:
                replaced.append("suspend_delay_s")
            kw["suspend_delay_s"] = clamped

    for name in _BOOL_FIELDS:
        v = raw.get(name, None)
        if v is None:
            continue
        if isinstance(v, bool):
            kw[name] = v
        else:
            replaced.append(name)

    if "update_opt_in" in raw:
        v = raw["update_opt_in"]
        if v is None or isinstance(v, bool):
            kw["update_opt_in"] = v
        else:
            replaced.append("update_opt_in")

    if "tab_bar" in raw:
        v = raw["tab_bar"]
        if v in TAB_BAR_MODES:
            kw["tab_bar"] = v
        else:
            replaced.append("tab_bar")

    return replace(d, **kw), tuple(replaced)  # type: ignore[arg-type]


def settings_to_raw(s: Settings) -> dict[str, object]:
    return {
        "visible": sorted(v.value for v in s.visible),
        "suspend_delay_s": s.suspend_delay_s,
        "notifications": s.notifications,
        "office_in_app": s.office_in_app,
        "autostart": s.autostart,
        "start_minimised": s.start_minimised,
        "update_opt_in": s.update_opt_in,
        "tab_bar": s.tab_bar,
        "keep_teams_active": s.keep_teams_active,
    }
