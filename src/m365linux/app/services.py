"""L3 services (08 batch 2): session, organisation, downloads, crash, update, system check.

Services never call coordinators (D-064). They receive ports and plain callbacks at construction and
report back through them.
"""

from __future__ import annotations

import logging
import os.path
import re
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from types import TracebackType
from urllib.parse import quote

from m365linux.app.common import write_audit
from m365linux.app.ports import (
    AuditPort,
    BasePageOwner,
    BrowserPort,
    ClockPort,
    CrashStorePort,
    DialogPort,
    FilePort,
    NetPort,
    PlatformPort,
    ReportPort,
    RestartPort,
    ViewPort,
)
from m365linux.app.types import CheckResult, PageId, TimerId
from m365linux.domain import catalogue as cat
from m365linux.domain.audev import crash_summary, intent, redact_text
from m365linux.domain.dlp import clean_filename, is_dangerous, target_path
from m365linux.domain.msg import message
from m365linux.domain.tenant import derive_org_hosts, own_org_host
from m365linux.domain.types import (
    AppPaths,
    AuditIntent,
    AuditType,
    LoadResult,
    MessageKey,
    NormalizedUrl,
    OrgHosts,
    UnsafePath,
)

log = logging.getLogger(__name__)

SIGNOUT_TIMEOUT_S = 10.0
ORG_LOOKUP_TIMEOUT_S = 20.0
UPDATE_INTERVAL_S = 24 * 3600.0
SIGNOUT_FAILED_SUFFIX = ".signout-failed"  # next start shows SIGNOUT_SERVER_FAILED (read by MOD-BOOT)
MAX_ISSUE_URL = 2048


# ================================================================ MOD-SES — session service
class SessionService(BasePageOwner):
    """Sign-out (D-068 B1): ① marker ② freeze (by MOD-WSC) ③ Microsoft sign-out ④ restart.

    MOD-BOOT is the only deleter of profile data; this service never deletes anything itself.
    """

    def __init__(
        self,
        files: FilePort,
        audit: AuditPort,
        clock: ClockPort,
        restart: RestartPort,
        paths: AppPaths,
        view: ViewPort,
    ):
        self._view = view
        self._files = files
        self._audit = audit
        self._clock = clock
        self._restart = restart
        self._paths = paths
        self._page: PageId | None = None
        self._timer: TimerId | None = None
        self._finished = False

    def write_intent_marker(self) -> bool:
        """Step ①: persist the sign-out intent before anything else (crash-safe)."""
        try:
            return self._files.write_marker(self._paths.wipe_marker)
        except Exception:
            log.warning("wipe marker write failed")
            return False

    def begin_server_signout(self, page: PageId | None, load: Callable[[PageId, str], None]) -> None:
        """Step ③ on a UTILITY page; ``page`` is None when offline or the page couldn't be created."""
        if page is None:
            self.finish(server_ok=False)
            return
        self._page = page
        self._timer = self._clock.schedule(SIGNOUT_TIMEOUT_S, lambda: self.finish(server_ok=False))
        try:
            load(page, cat.sign_out_url())
        except Exception:
            self.finish(server_ok=False)

    def on_load_finished(self, page: PageId, result: LoadResult) -> None:
        if page == self._page:
            self.finish(server_ok=result is LoadResult.OK)

    def on_closed(self, page: PageId) -> None:
        if page == self._page:
            self.finish(server_ok=False)

    def finish(self, server_ok: bool) -> None:
        """Step ④ (exactly once)."""
        if self._finished:
            return
        self._finished = True
        try:
            if self._timer is not None:
                self._clock.cancel(self._timer)
            if not server_ok and not self._write_failed_marker():
                # Next start can't tell the user, so tell them now (the wipe still happens at restart).
                self._view.show_message(message(MessageKey.SIGNOUT_SERVER_FAILED))
            write_audit(self._audit, self._clock, (intent(AuditType.SIGNOUT, None, None),))
        except Exception:
            log.exception("sign-out finish step failed")
        finally:
            try:
                self._restart.restart()
            except Exception:
                log.exception("restart failed")
                self._view.show_message(message(MessageKey.SIGNOUT_RESTART_FAILED))

    def _write_failed_marker(self) -> bool:
        try:
            return self._files.write_marker(self._paths.wipe_marker + SIGNOUT_FAILED_SUFFIX)
        except Exception:
            log.error("sign-out status marker failed")
            return False


# ================================================================ MOD-ORG — organisation service
class OrgService(BasePageOwner):
    """Owner of ORG_LOOKUP pages (UC-02). Learns hosts only from the bound lookup page (D-065 B5)."""

    def __init__(
        self,
        dialogs: DialogPort,
        audit: AuditPort,
        clock: ClockPort,
        on_result: Callable[[OrgHosts | None, PageId], None],
        load: Callable[[PageId, str], None] | None = None,
    ):
        self._dialogs = dialogs
        self._audit = audit
        self._clock = clock
        self._on_result = on_result
        self._load = load  # app-starts the lookup page's second address
        self._page: PageId | None = None
        self._timer: TimerId | None = None
        self._asking = False
        self._my_host: str | None = None  # an organisation's own OneDrive address, while its SharePoint is looked up

    @property
    def active(self) -> bool:
        return self._page is not None

    def start(self, page: PageId) -> None:
        self._page = page
        self._asking = False
        self._my_host = None
        self._timer = self._clock.schedule(ORG_LOOKUP_TIMEOUT_S, self.on_timeout)

    def on_org_candidate(self, page: PageId, url: NormalizedUrl) -> None:
        if page != self._page or self._asking:
            return  # FN-ORG-01: any other page, or after the first candidate, is ignored
        try:
            hosts = derive_org_hosts(url)
        except Exception:
            # An organisation with its own addresses: OneDrive's comes first, then SharePoint's (no derivation).
            own, my, load = own_org_host(url), self._my_host, self._load
            if own is None or own == my or (my is None and load is None):
                self._finish(None, (intent(AuditType.ORG_REJECTED, None, None),))
                return
            if my is not None:
                hosts = OrgHosts(site_host=own, my_host=my)
            elif load is not None:
                self._my_host = own
                if self._timer is not None:
                    self._clock.cancel(self._timer)
                self._timer = self._clock.schedule(ORG_LOOKUP_TIMEOUT_S, self.on_timeout)
                try:
                    load(page, cat.ORG_SITE_LOOKUP_URL)
                except Exception:
                    self._finish(None, ())
                return
        self._asking = True
        if self._timer is not None:
            self._clock.cancel(self._timer)
            self._timer = None

        def answer(ok: bool) -> None:
            etype = AuditType.ORG_CONFIRMED if ok else AuditType.ORG_REJECTED
            self._finish(hosts if ok else None, (intent(etype, None, None),))

        try:
            self._dialogs.confirm_org(hosts, answer)
        except Exception:
            log.exception("organisation dialog failed")
            self._finish(None, (intent(AuditType.ORG_REJECTED, None, None),))

    def on_closed(self, page: PageId) -> None:
        if page == self._page and not self._asking:
            self._finish(None, ())

    def on_timeout(self) -> None:
        if self._page is not None and not self._asking:
            self._finish(None, ())

    def _finish(self, hosts: OrgHosts | None, audit: tuple[AuditIntent, ...]) -> None:
        page = self._page
        if page is None:
            return
        self._page = None
        self._asking = False
        self._my_host = None
        if self._timer is not None:
            self._clock.cancel(self._timer)
            self._timer = None
        write_audit(self._audit, self._clock, audit)
        self._on_result(hosts, page)


# ================================================================ MOD-DL — download service
@dataclass
class _Job:
    request_id: int
    staged: str
    name: str


class DownloadService:
    """Staging → confirm → move (D-065 B2). One dialog at a time; never opens or chmods anything."""

    def __init__(
        self,
        dialogs: DialogPort,
        files: FilePort,
        view: ViewPort,
        audit: AuditPort,
        clock: ClockPort,
        staging_root: str,
        default_dir: str,
    ):
        self._dialogs = dialogs
        self._files = files
        self._view = view
        self._audit = audit
        self._clock = clock
        self._staging = staging_root.rstrip("/")
        self._default_dir = default_dir
        self._queue: list[_Job] = []
        self._current: _Job | None = None

    # DownloadSink (called by MOD-POLC)
    def on_staged(self, request_id: int, staged_path: str, suggested_name: str) -> None:
        self._queue.append(_Job(request_id, staged_path, suggested_name))
        if self._current is None:
            self._next()

    def refuse(self, request_id: int, staged_path: str) -> None:
        """A staged file MOD-POLC did not admit (unknown request, page gone, sign-out): delete it."""
        self._discard(_Job(request_id, staged_path, ""), AuditType.DOWNLOAD_REFUSED)

    def cancel_all(self) -> None:
        jobs = ([self._current] if self._current else []) + self._queue
        self._queue = []
        self._current = None
        for job in jobs:
            self._discard(job, AuditType.DOWNLOAD_CANCELLED)

    def _next(self) -> None:
        while self._queue:
            job = self._queue.pop(0)
            if not self._staged_ok(job):
                self._discard(job, AuditType.DOWNLOAD_REFUSED)
                continue
            self._current = job
            try:
                name = clean_filename(job.name)
                self._dialogs.confirm_download(name, is_dangerous(name), self._default_dir, self._answer_cb(job, name))
            except Exception:
                log.exception("download dialog failed")
                self._view.show_message(message(MessageKey.DOWNLOAD_FAILED, name="the file"))
                self._discard(job, AuditType.DOWNLOAD_REFUSED)
                self._current = None
                continue
            return
        self._current = None

    def _staged_ok(self, job: _Job) -> bool:
        """The staged file must sit in its own request folder under the staging root (D-067)."""
        try:
            real = self._files.realpath(job.staged)
            folder = f"{self._staging}/{job.request_id}/"
            inside = real.startswith(folder) and "/" not in real[len(folder) :]
            return inside and not self._files.is_symlink(job.staged)
        except Exception:
            return False

    def _answer_cb(self, job: _Job, shown_name: str) -> Callable[[str | None], None]:
        def cb(path: str | None) -> None:
            if self._current is not job:
                return  # cancelled meanwhile
            if not path:
                self._discard(job, AuditType.DOWNLOAD_CANCELLED)
                self._done()
                return
            folder, final = os.path.split(path)
            final = clean_filename(final)
            if is_dangerous(final) and not is_dangerous(shown_name):
                # The user renamed it to a dangerous type: warn again (FN-DL-01).
                self._dialogs.confirm_download(final, True, folder or self._default_dir, self._answer_cb(job, final))
                return
            self._place(job, folder or self._default_dir, final)

        return cb

    def _place(self, job: _Job, folder: str, name: str) -> None:
        try:
            real_folder = self._files.realpath(folder)
            candidate = os.path.join(real_folder, name)
            target, needs_confirm = target_path(
                real_folder, name, self._files.exists(candidate), self._files.is_symlink(candidate)
            )
        except UnsafePath:
            self._fail(job)
            return
        except Exception:
            self._fail(job)
            return
        if needs_confirm:

            def overwrite(ok: bool) -> None:
                if self._current is not job:
                    return
                if ok:
                    self._move(job, target, overwrite=True)
                else:
                    self._discard(job, AuditType.DOWNLOAD_CANCELLED)
                    self._done()

            self._dialogs.confirm_overwrite(target, overwrite)
            return
        self._move(job, target, overwrite=False)

    def _move(self, job: _Job, target: str, overwrite: bool) -> None:
        try:
            ok = self._files.move_staged(job.staged, target, overwrite)
        except Exception:
            ok = False
        if ok:
            write_audit(self._audit, self._clock, (intent(AuditType.DOWNLOAD_SAVED, None, None),))
            self._done()
        else:
            self._fail(job)

    def _fail(self, job: _Job) -> None:
        self._view.show_message(message(MessageKey.DOWNLOAD_FAILED, name=clean_filename(job.name)))
        self._discard(job, AuditType.DOWNLOAD_REFUSED)
        self._done()

    def _deletable(self, job: _Job) -> bool:
        """Only ever delete an entry directly inside ``<staging>/<request id>/`` (the engine-reported path
        is untrusted). ``delete_file`` unlinks, so a symlink there is removed without touching its target."""
        try:
            folder = f"{self._staging}/{job.request_id}"
            norm = os.path.normpath(job.staged)
            if os.path.dirname(norm) != folder or not os.path.basename(norm):
                return False
            return self._files.realpath(folder) == self._files.realpath(os.path.dirname(norm))
        except Exception:
            return False

    def _discard(self, job: _Job, etype: AuditType) -> None:
        if self._deletable(job):
            try:
                self._files.delete_file(job.staged)
            except Exception:
                log.warning("staged file delete failed")
        else:
            log.warning("staged path outside its request folder: not deleted")
        write_audit(self._audit, self._clock, (intent(etype, None, None),))

    def _done(self) -> None:
        self._current = None
        self._next()


# ================================================================ MOD-CRASH — crash service
class CrashService:
    """Text-only crash records, redacted; manual report through a pre-filled issue (D-048, D-055 B7)."""

    def __init__(
        self,
        store: CrashStorePort,
        dialogs: DialogPort,
        browser: BrowserPort,
        audit: AuditPort,
        clock: ClockPort,
        home_dirs: tuple[str, ...],
        runtime_dir: str | None,
        app_version: str,
        issue_url: str,
    ):
        self._store = store
        self._dialogs = dialogs
        self._browser = browser
        self._audit = audit
        self._clock = clock
        self._home_dirs = home_dirs
        self._runtime_dir = runtime_dir
        self._version = app_version
        self._issue_url = issue_url  # empty until the public repository exists → reporting disabled

    def install(self) -> None:
        sys.excepthook = self._sys_hook
        threading.excepthook = self._thread_hook

    def _sys_hook(self, et: type[BaseException], ev: BaseException, tb: TracebackType | None) -> None:
        self.record(et, ev, tb)

    def _thread_hook(self, args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            self.record(args.exc_type, args.exc_value, args.exc_traceback)

    def record(self, et: type[BaseException], ev: BaseException, tb: TracebackType | None) -> None:
        try:
            text = "".join(traceback.format_exception(et, ev, tb))
            red = redact_text(f"m365linux {self._version}\n{text}", self._home_dirs, self._runtime_dir)
            self._store.write(red.text)
            write_audit(self._audit, self._clock, (intent(AuditType.CRASH, None, None),))
        except Exception:  # the crash handler must never raise
            log.error("crash record failed")

    def has_unoffered(self) -> bool:
        try:
            return self._store.newest_unoffered() is not None
        except Exception:
            return False

    def offer_report(self) -> None:
        if not self._issue_url:
            return  # nowhere to report yet: records stay local, no pointless dialog (D-099)
        try:
            text = self._store.newest_unoffered()
        except Exception:
            return
        if text is None:
            return

        def answer(ok: bool) -> None:
            try:
                self._store.mark_offered()
            except Exception:
                log.warning("mark offered failed")
            if ok and self._issue_url:
                self._browser.open(self.issue_link(text))

        self._dialogs.preview_crash_report(text, answer)

    def issue_link(self, text: str) -> str:
        """Fixed issue URL with a short, re-redacted summary only (≤ 2048 characters)."""
        summary = crash_summary(redact_text(text, self._home_dirs, self._runtime_dir), self._version)
        body = quote("Please paste the crash details the app showed you below this line.\n", safe="")
        base = f"{self._issue_url}?body={body}&title="
        title = quote(summary, safe="")
        while len(base) + len(title) > MAX_ISSUE_URL and summary:
            summary = summary[: max(0, len(summary) - 50)]
            title = quote(summary, safe="")
        return base + title


# ================================================================ MOD-UPD — update service
_VERSION_RE = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", re.ASCII)


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Strict ``X.Y.Z`` (ASCII digits only); one trailing newline allowed."""
    if text.endswith("\n"):
        text = text[:-1]
    if not _VERSION_RE.fullmatch(text):
        return None
    a, b, c = (int(x) for x in text.split("."))
    return a, b, c


def in_background[T](clock: ClockPort, work: Callable[[], T], done: Callable[[T], None]) -> None:
    """Run ``work`` on its own thread so the window never waits; ``done(result)`` runs on the UI thread."""
    box: list[T] = []
    threading.Thread(target=lambda: box.append(work()), daemon=True).start()

    def poll() -> None:
        if box:
            done(box[0])
        else:
            clock.schedule(0.1, poll)

    clock.schedule(0.1, poll)


class UpdateService:
    """Opt-in update notice (FR-F10-05a/b, 06). Never downloads or installs anything."""

    def __init__(
        self,
        net: NetPort,
        view: ViewPort,
        browser: BrowserPort,
        clock: ClockPort,
        current_version: str,
        version_url: str,
        releases_url: str,
    ):
        self._net = net
        self._view = view
        self._browser = browser
        self._clock = clock
        self._current = parse_version(current_version.split(".dev", maxsplit=1)[0].split("+", maxsplit=1)[0])
        self._version_url = version_url
        self._releases_url = releases_url
        self._enabled = False
        self._timer: TimerId | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_opt_in(self, enabled: bool) -> None:
        self._enabled = enabled
        if self._timer is not None:
            self._clock.cancel(self._timer)
            self._timer = None
        if enabled and self._version_url:
            self._timer = self._clock.schedule(60.0, self._periodic)

    def _periodic(self) -> None:
        self.check_now()
        if self._enabled:
            self._timer = self._clock.schedule(UPDATE_INTERVAL_S, self._periodic)

    def check_now(self) -> None:
        if not self._enabled or self._current is None:
            return
        latest = self._latest()
        if latest is not None and latest > self._current:
            self._notify(latest)

    def check_manually(self, done: Callable[[str | None, bool], None]) -> None:
        """Settings' Check for updates button: one check, opted in or not. ``done(newer version or None, checked)``
        runs on the UI thread; a newer version also shows the usual notice."""

        def checked(latest: tuple[int, int, int] | None) -> None:
            if latest is None or self._current is None:
                done(None, False)
            elif latest > self._current:
                self._notify(latest)
                done(".".join(str(x) for x in latest), True)
            else:
                done(None, True)

        in_background(self._clock, self._latest, checked)

    def _latest(self) -> tuple[int, int, int] | None:
        """The published version, or None when it cannot be read. Safe on any thread."""
        if not self._version_url:
            return None
        try:
            return parse_version(self._net.get_text(self._version_url, 4096, 10.0))
        except Exception:
            return None

    def _notify(self, latest: tuple[int, int, int]) -> None:
        url = self._releases_url
        version = ".".join(str(x) for x in latest)
        self._view.show_message(message(MessageKey.UPDATE_AVAILABLE, version=version), action=lambda: self._open(url))

    def _open(self, url: str) -> None:
        if url:
            self._browser.open(url)


# ================================================================ MOD-CHECK — system check
class SystemCheck:
    """``--check`` use case (FR-PLAT-06, UC-16)."""

    def __init__(self, platform: PlatformPort, report: ReportPort):
        self._platform = platform
        self._report = report

    def run(self) -> int:
        ok = True
        try:
            results = self._platform.system_checks()
        except Exception:
            results = (CheckResult("system checks", False, "the checks could not run", "check-my-system"),)
        for r in results:
            self._report.line(r)
            ok = ok and r.ok
        return self._report.finish(ok)
