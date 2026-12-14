"""In-memory fakes for the application ports (08 B2.0). They record every call for assertions.

``FakeClock`` never runs scheduled work by itself: tests call ``run_due()`` / ``advance()``. That is how
the tests prove the [sync] rule — nothing but ``schedule`` may happen inside a decision call.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime

from m365linux.app.types import CheckResult, PageId, PlatformCaps, ProfileState, SandboxStatus, SidebarModel, TimerId
from m365linux.domain.types import (
    AuditEvent,
    CommitObservation,
    LoadResult,
    MailFields,
    NormalizedUrl,
    OrgHosts,
    PageKind,
    PermissionType,
    ServiceId,
    Settings,
    UserMessage,
    UtilityPurpose,
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.utc = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
        self._next = 1
        self.tasks: dict[TimerId, tuple[float, Callable[[], None]]] = {}

    def now_utc(self) -> datetime:
        return self.utc

    def monotonic(self) -> float:
        return self.t

    def schedule(self, delay_s: float, fn: Callable[[], None]) -> TimerId:
        tid = self._next
        self._next += 1
        self.tasks[tid] = (self.t + delay_s, fn)
        return tid

    def cancel(self, t: TimerId) -> None:
        self.tasks.pop(t, None)

    def run_due(self) -> int:
        """Run every task due now, including tasks scheduled by tasks (bounded)."""
        for ran in range(1000):
            due = sorted((when, tid) for tid, (when, _) in self.tasks.items() if when <= self.t)
            if not due:
                return ran
            _, tid = due[0]
            _, fn = self.tasks.pop(tid)
            fn()
        raise AssertionError("scheduler loop")

    def advance(self, seconds: float) -> None:
        self.t += seconds
        self.run_due()


class FakeEngine:
    def __init__(self) -> None:
        self._next = 100
        self.created: list[tuple[PageKind, ServiceId | None, UtilityPurpose | None]] = []
        self.loads: list[tuple[PageId, str]] = []
        self.lifecycle: list[tuple[PageId, bool]] = []
        self.closed: list[PageId] = []
        self.answers: list[tuple[PageId, int, bool]] = []
        self.cancelled: list[int] = []
        self.downloads: list[tuple[PageId, str]] = []

    def create_page(self, kind: PageKind, service: ServiceId | None, purpose: UtilityPurpose | None = None) -> PageId:
        self._next += 1
        self.created.append((kind, service, purpose))
        return self._next

    def create_popup_page(self, opener: PageId) -> PageId:
        self._next += 1
        return self._next

    def load(self, page: PageId, url: str) -> None:
        self.loads.append((page, url))

    def set_lifecycle(self, page: PageId, discarded: bool) -> None:
        self.lifecycle.append((page, discarded))

    def close_page(self, page: PageId) -> None:
        self.closed.append(page)

    def answer_permission(self, page: PageId, request_id: int, grant: bool) -> None:
        self.answers.append((page, request_id, grant))

    def cancel_download(self, request_id: int) -> None:
        self.cancelled.append(request_id)

    def download(self, page: PageId, url: str) -> None:
        self.downloads.append((page, url))

    def engine_version(self) -> str:
        return "6.12.0"


class FakeView:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.messages: list[UserMessage] = []
        self.actions: list[Callable[[], None] | None] = []

    def show_service(self, s: ServiceId, page: PageId) -> None:
        self.calls.append(("show_service", s, page))

    def show_welcome(self) -> None:
        self.calls.append(("show_welcome",))

    def show_offline(self, s: ServiceId) -> None:
        self.calls.append(("show_offline", s))

    def show_message(self, m: UserMessage, action: Callable[[], None] | None = None) -> None:
        self.messages.append(m)
        self.actions.append(action)

    def update_sidebar(self, vm: SidebarModel) -> None:
        self.calls.append(("update_sidebar", vm))

    def show_popup(self, page: PageId, host: str) -> None:
        self.calls.append(("show_popup", page, host))

    def bring_to_front(self) -> None:
        self.calls.append(("bring_to_front",))

    def start_hidden(self) -> None:
        self.calls.append(("start_hidden",))

    def quit(self, code: int) -> None:
        self.calls.append(("quit", code))

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


class FakeDialogs:
    def __init__(self) -> None:
        self.permission: list[tuple[ServiceId, frozenset[PermissionType], str, Callable[[bool, bool], None]]] = []
        self.downloads: list[tuple[str, bool, str, Callable[[str | None], None]]] = []
        self.overwrites: list[tuple[str, Callable[[bool], None]]] = []
        self.orgs: list[tuple[OrgHosts, Callable[[bool], None]]] = []
        self.sign_outs: list[Callable[[bool], None]] = []
        self.update_opt_in: list[Callable[[bool], None]] = []
        self.crash: list[tuple[str, Callable[[bool], None]]] = []
        self.dismissed = 0

    def ask_permission(self, service, ptypes, host, on_answer) -> None:
        self.permission.append((service, ptypes, host, on_answer))

    def confirm_download(self, name, dangerous, default_dir, on_answer) -> None:
        self.downloads.append((name, dangerous, default_dir, on_answer))

    def confirm_overwrite(self, path, on_answer) -> None:
        self.overwrites.append((path, on_answer))

    def confirm_org(self, hosts, on_answer) -> None:
        self.orgs.append((hosts, on_answer))

    def confirm_sign_out(self, on_answer) -> None:
        self.sign_outs.append(on_answer)

    def ask_update_opt_in(self, on_answer) -> None:
        self.update_opt_in.append(on_answer)

    def preview_crash_report(self, text, on_answer) -> None:
        self.crash.append((text, on_answer))

    def dismiss_all(self) -> None:
        self.dismissed += 1

    def total(self) -> int:
        return (len(self.permission) + len(self.downloads) + len(self.overwrites) + len(self.orgs)
                + len(self.update_opt_in) + len(self.crash) + len(self.sign_outs))  # fmt: skip


class FakeAudit:
    def __init__(self, fail: bool = False) -> None:
        self.events: list[AuditEvent] = []
        self.fail = fail

    def write(self, ev: AuditEvent) -> None:
        if self.fail:
            raise OSError("disk full")
        self.events.append(ev)

    def types(self) -> list[str]:
        return [e.etype.name for e in self.events]


class FakeBrowser:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.opened: list[str] = []

    def open(self, url: str) -> bool:
        self.opened.append(url)
        return self.ok


class FakeStore:
    def __init__(self, settings: Mapping[str, object] | None = None, profile: Mapping[str, object] | None = None):
        self.settings: Mapping[str, object] = dict(settings or {})
        self.profile: Mapping[str, object] = dict(profile or {})
        self.saved_settings: list[Settings] = []
        self.saved_profile: list[ProfileState] = []

    def load_settings(self) -> Mapping[str, object]:
        return self.settings

    def save_settings(self, s: Settings) -> None:
        self.saved_settings.append(s)

    def load_profile_state(self) -> Mapping[str, object]:
        return self.profile

    def save_profile_state(self, p: ProfileState) -> None:
        self.saved_profile.append(p)


class FakeNotify:
    def __init__(self) -> None:
        self.enabled: list[bool] = []

    def available(self) -> bool:
        return True

    def set_enabled(self, on: bool) -> None:
        self.enabled.append(on)


class FakePlatform:
    def __init__(self, sandbox_ok: bool = True, screenshare: bool = True) -> None:
        self.sandbox_ok = sandbox_ok
        self.caps = PlatformCaps("x11", screenshare=screenshare, screenshare_reason=None if screenshare else "wayland")
        self.verified: list[tuple[int, int]] = []
        self.autostart: list[bool] = []
        self.checks: tuple[CheckResult, ...] = ()

    def capabilities(self) -> PlatformCaps:
        return self.caps

    def verify_sandbox(self, pid: int, start_time: int) -> SandboxStatus:
        self.verified.append((pid, start_time))
        return SandboxStatus(self.sandbox_ok, "ok" if self.sandbox_ok else "no seccomp")

    def system_checks(self) -> tuple[CheckResult, ...]:
        return self.checks

    def set_autostart(self, on: bool) -> bool:
        self.autostart.append(on)
        return True


@dataclass
class FakeFiles:
    existing: set[str] = field(default_factory=set)
    symlinks: set[str] = field(default_factory=set)
    moved: list[tuple[str, str, bool]] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    markers: list[str] = field(default_factory=list)
    marker_ok: bool = True
    move_ok: bool = True

    def exists(self, p: str) -> bool:
        return p in self.existing

    def is_symlink(self, p: str) -> bool:
        return p in self.symlinks

    def realpath(self, p: str) -> str:
        return p.rstrip("/") or "/"

    def move_staged(self, src: str, dst: str, overwrite: bool) -> bool:
        self.moved.append((src, dst, overwrite))
        if self.move_ok:
            self.existing.add(dst)
        return self.move_ok

    def delete_file(self, p: str) -> None:
        self.deleted.append(p)

    def write_marker(self, p: str) -> bool:
        if self.marker_ok:
            self.markers.append(p)
        return self.marker_ok

    def has_marker(self, p: str) -> bool:
        return p in self.markers


class FakeRestart:
    def __init__(self) -> None:
        self.count = 0

    def restart(self) -> None:
        self.count += 1


class RecordingOwner:
    """PageOwner that records every routed event."""

    def __init__(self) -> None:
        self.events: list[tuple] = []

    def on_commit(self, page: PageId, obs: CommitObservation | None, url: NormalizedUrl) -> None:
        self.events.append(("commit", page, obs, url))

    def on_load_finished(self, page: PageId, result: LoadResult) -> None:
        self.events.append(("load_finished", page, result))

    def on_closed(self, page: PageId) -> None:
        self.events.append(("closed", page))

    def on_org_candidate(self, page: PageId, url: NormalizedUrl) -> None:
        self.events.append(("org_candidate", page, url))

    def on_renderer_started(self, page: PageId, pid: int, start_time: int) -> None:
        self.events.append(("renderer_started", page, pid, start_time))

    def names(self) -> list[str]:
        return [e[0] for e in self.events]


class FakeHooks:
    """WorkspaceHooks fake: tracks which page is shown."""

    def __init__(self) -> None:
        self.shown: set[PageId] = set()
        self.opened: list[tuple[ServiceId, NormalizedUrl | None, MailFields | None]] = []
        self.observations: list[CommitObservation] = []
        self.pages: dict[ServiceId, PageId] = {}
        self.sign_outs = 0

    def open_in_service(self, s: ServiceId, url: NormalizedUrl | None, compose: MailFields | None) -> None:
        self.opened.append((s, url, compose))

    def sign_out(self) -> None:
        self.sign_outs += 1

    def observation(self, obs: CommitObservation) -> None:
        self.observations.append(obs)

    def is_shown(self, page: PageId) -> bool:
        return page in self.shown

    def page_for_service(self, s: ServiceId) -> PageId | None:
        return self.pages.get(s)
