"""MOD-SIGNIN — account state from committed loads only (FN-SIGNIN-01…03). No cookie inspection."""

from __future__ import annotations

from m365linux.domain import catalogue as cat
from m365linux.domain.audev import intent
from m365linux.domain.types import AuditIntent, AuditType, CommitObservation, PageKind, SignInState


def initial_signin_state() -> SignInState:
    return SignInState.UNKNOWN


def observe_commit(state: SignInState, obs: CommitObservation) -> tuple[SignInState, tuple[AuditIntent, ...]]:
    new = state
    if obs.page_kind not in (PageKind.SERVICE, PageKind.POPUP):
        return state, ()
    if obs.on_signin_path:
        if obs.page_kind is PageKind.POPUP:
            if state in (SignInState.UNKNOWN, SignInState.SIGNED_OUT):
                new = SignInState.SIGNING_IN
        elif state in (SignInState.UNKNOWN, SignInState.SIGNED_OUT):
            new = SignInState.SIGNING_IN
        elif state is SignInState.SIGNED_IN and not obs.app_started:
            new = SignInState.EXPIRED
    elif obs.service is not None and obs.page_kind is PageKind.SERVICE and not cat.is_sign_in_host(obs.url):
        new = SignInState.SIGNED_IN
    if new is state:
        return state, ()
    return new, (intent(AuditType.SIGNIN_STATE, obs.service, obs.url),)


def on_signed_out(state: SignInState) -> tuple[SignInState, tuple[AuditIntent, ...]]:
    return SignInState.SIGNED_OUT, (intent(AuditType.SIGNOUT, None, None),)
