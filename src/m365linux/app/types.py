"""Application-layer types (08 B2.0)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from m365linux.domain.types import OrgHosts, RememberedPermissions, ServiceId

PageId = int
TimerId = int


class GateState(Enum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


@dataclass(frozen=True)
class StartupInput:
    mode: str  # "normal" | "check"
    removed_env: tuple[str, ...] = ()
    wipe_failed: bool = False
    previous_session_exists: bool = False  # D-067: profile-state file present
    default_dir: str = ""  # D-067: XDG download dir, fallback ~/Downloads
    signout_server_failed: bool = False


@dataclass(frozen=True)
class ProfileState:
    org: OrgHosts | None = None
    remembered: RememberedPermissions = field(default_factory=RememberedPermissions)
    personal: bool = False  # signed in with a personal Microsoft account (D-094); wiped with the profile
    snap_notice_shown: bool = False  # the snap's camera/microphone notice, once after sign-in (ADR-0019); wiped too


@dataclass(frozen=True)
class SidebarItem:
    service: ServiceId
    name: str
    enabled: bool
    active: bool
    offline: bool


@dataclass(frozen=True)
class SidebarModel:
    items: tuple[SidebarItem, ...]
    signed_in: bool


@dataclass(frozen=True)
class PlatformCaps:
    display: str  # "x11" | "wayland" | "other"
    screenshare: bool
    screenshare_reason: str | None = None
    snap_off: tuple[str, ...] = ()  # the snap's camera/microphone plugs that are not connected (ADR-0019)


@dataclass(frozen=True)
class SandboxStatus:
    ok: bool
    detail: str


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    fix_anchor: str | None = None
