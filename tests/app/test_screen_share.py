"""M4 screen sharing and calls in MOD-POLC (D-084): the picker is the question, never remembered."""

from __future__ import annotations

from m365linux.app.types import PlatformCaps
from m365linux.domain.msg import message
from m365linux.domain.types import MessageKey, PageKind, PermDecisionKind, PermissionType, ServiceId

from .test_policy import TEAMS_ORIGIN, Rig


def test_shown_teams_page_may_open_picker_without_queueing_a_question():
    r = Rig()
    page = r.teams()
    assert r.p.decide_screen_share(page, TEAMS_ORIGIN) is PermDecisionKind.ASK
    r.clock.run_due()
    assert r.dialogs.permission == []  # the picker is the question


def test_no_x11_denies_with_message():
    r = Rig()
    r.p.set_caps(PlatformCaps("wayland", screenshare=False, screenshare_reason="wayland"))
    page = r.teams()
    assert r.p.decide_screen_share(page, TEAMS_ORIGIN) is PermDecisionKind.DENY
    r.clock.run_due()
    assert r.view.messages == [message(MessageKey.SCREENSHARE_UNAVAILABLE)]


def test_hidden_frozen_foreign_and_non_service_denied():
    r = Rig()
    hidden = r.teams(shown=False)
    assert r.p.decide_screen_share(hidden, TEAMS_ORIGIN) is PermDecisionKind.DENY
    page = r.teams()
    assert r.p.decide_screen_share(page, "https://evil.example") is PermDecisionKind.DENY
    outlook = r.p.create_page(PageKind.SERVICE, r.owner, ServiceId.OUTLOOK)
    r.hooks.shown.add(outlook)
    assert r.p.decide_screen_share(outlook, "https://outlook.office.com") is PermDecisionKind.DENY
    assert r.p.decide_screen_share(999, TEAMS_ORIGIN) is PermDecisionKind.DENY
    r.p.freeze()
    assert r.p.decide_screen_share(page, TEAMS_ORIGIN) is PermDecisionKind.DENY


def test_two_cancels_deny_for_the_session_and_nothing_is_remembered():
    r = Rig()
    page = r.teams()
    r.p.screen_share_answered(page, TEAMS_ORIGIN, False)
    r.p.screen_share_answered(page, TEAMS_ORIGIN, False)
    assert r.p.decide_screen_share(page, TEAMS_ORIGIN) is PermDecisionKind.DENY
    assert r.p.remembered.entries == frozenset()
    assert r.audit.types().count("PERM_DENIED") == 2


def test_chosen_share_is_audited_not_remembered():
    r = Rig()
    page = r.teams()
    r.p.screen_share_answered(page, TEAMS_ORIGIN, True)
    assert "PERM_GRANTED" in r.audit.types() and r.p.remembered.entries == frozenset()


def test_withdrawn_question_never_shows():
    r = Rig()
    page = r.teams()
    assert r.p.decide_permission(page, 7, TEAMS_ORIGIN, PermissionType.MIC) is PermDecisionKind.ASK
    r.p.withdraw_ask(7)
    r.clock.run_due()
    assert r.dialogs.permission == []
