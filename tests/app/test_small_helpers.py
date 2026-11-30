"""Small helpers the D-087 catalogue showed without a direct test."""

from __future__ import annotations

import os
import sys
import threading

import pytest

from m365linux.app.ports import BasePageOwner, NetError
from m365linux.boot import guard
from m365linux.domain.types import LoadResult, Origin, PageKind, UtilityPurpose
from m365linux.domain.url import parse_url

from .test_coordinators import World
from .test_services import FakeCrashStore


def test_base_page_owner_ignores_everything():
    o = BasePageOwner()
    u = parse_url("https://teams.microsoft.com/")
    assert (o.on_load_finished(1, LoadResult.OK), o.on_closed(1), o.on_org_candidate(1, u),
            o.on_renderer_started(1, 2, 3), o.on_commit(1, None, u)) == (None,) * 5  # fmt: skip


def test_origin_repr_hides_port_and_path():
    assert repr(Origin("https", "teams.microsoft.com", 443)) == "Origin(https://teams.microsoft.com)"


def test_retry_org_starts_a_new_lookup():
    w = World()
    w.boot()
    w.ws.retry_org()
    assert any(c[0] is PageKind.UTILITY and c[2] is UtilityPurpose.ORG_LOOKUP for c in w.engine.created)


def test_apply_environment_replaces_the_process_environment(monkeypatch):
    monkeypatch.setenv("M365LINUX_TEST_DROP", "x")
    saved = dict(os.environ)
    try:
        guard.apply_environment({"HOME": "/home/u", "LANG": "C"})
        assert dict(os.environ) == {"HOME": "/home/u", "LANG": "C"}
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_crash_hooks_record_redacted_reports():
    from m365linux.app.services import CrashService

    from .fakes import FakeAudit, FakeBrowser, FakeClock, FakeDialogs

    store = FakeCrashStore()
    c = CrashService(store, FakeDialogs(), FakeBrowser(), FakeAudit(), FakeClock(), ("/home/anna",), None, "1.0", "")
    old_sys, old_thread = sys.excepthook, threading.excepthook
    try:
        c.install()
        assert sys.excepthook == c._sys_hook and threading.excepthook == c._thread_hook
        try:
            raise ValueError("/home/anna/secret.txt")
        except ValueError as e:
            sys.excepthook(type(e), e, e.__traceback__)
            threading.excepthook(threading.ExceptHookArgs((type(e), e, e.__traceback__, None)))
        threading.excepthook(threading.ExceptHookArgs((SystemExit, None, None, None)))  # nothing to record
    finally:
        sys.excepthook, threading.excepthook = old_sys, old_thread
    assert len(store.records) == 2 and all("/home/anna" not in t for t in store.records)


def test_https_client_refuses_redirects():
    from m365linux.infra.net import _NoRedirect

    with pytest.raises(NetError):
        _NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://evil.example/")


def test_local_files_basics(tmp_path):
    from m365linux.infra.stores import LocalFiles

    f = LocalFiles()
    (tmp_path / "a").write_text("x")
    os.symlink(tmp_path / "a", tmp_path / "l")
    assert f.exists(str(tmp_path / "a")) and not f.exists(str(tmp_path / "nope"))
    assert f.is_symlink(str(tmp_path / "l")) and not f.is_symlink(str(tmp_path / "a"))
    assert f.realpath(str(tmp_path / "l")) == str((tmp_path / "a").resolve())


def test_personal_account_opens_outlook_at_its_personal_address():
    """Round-2 trace 2026-11-28: Outlook at outlook.office.com asked to sign in again (D-094)."""
    from m365linux.app.common import profile_from_raw, profile_to_raw
    from m365linux.domain.types import ServiceId

    w = World()
    w.boot()
    w.ws.sign_in()
    teams = w.page(ServiceId.TEAMS)
    w.commit(teams, "https://teams.live.com/v2/")  # Microsoft moved Teams to the personal address
    w.ws.select_service(ServiceId.OUTLOOK)
    assert any(u == "https://outlook.live.com/mail/" for _, u in w.engine.loads)
    saved = w.store.saved_profile[-1]
    assert saved.personal and profile_from_raw(profile_to_raw(saved))[0].personal


def test_meeting_link_waits_for_start_up_then_opens_in_teams():
    """D-101: a link given at start opens after the start-up gate, in the Teams tab."""
    from m365linux.domain.msg import message
    from m365linux.domain.types import MessageKey, ServiceId

    link = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_abc%40thread.v2/0"
    w = World()
    w.ws.open_link(link)  # before the gate: kept
    assert w.engine.loads == []
    w.boot()
    assert any(u == link for _, u in w.engine.loads) and w.page(ServiceId.TEAMS) is not None
    assert ("bring_to_front",) in w.view.calls
    w.ws.open_link("https://evil.example/l/x")
    assert w.view.messages[-1] == message(MessageKey.BLOCKED_LINK)


def test_starting_the_app_again_shows_the_window():
    """A second launch without a link (launcher, dock) sends an empty line: the running app comes forward."""
    w = World()
    w.boot()
    w.view.calls.clear()
    pages = len(w.engine.loads)
    w.ws.open_link("")
    assert ("bring_to_front",) in w.view.calls and len(w.engine.loads) == pages
