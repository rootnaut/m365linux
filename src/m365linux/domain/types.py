"""Shared domain types (08 §0). Pure: standard library only, all values immutable.

Sensitive types override ``__repr__``/``__str__`` so that tracebacks and logs show
scheme and host only (D-064, D-067).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from types import MappingProxyType


# ---------------------------------------------------------------- 0.1 enums
class ServiceId(Enum):
    TEAMS = "teams"
    OUTLOOK = "outlook"
    WORD = "word"
    EXCEL = "excel"
    POWERPOINT = "powerpoint"
    ONEDRIVE = "onedrive"
    SHAREPOINT = "sharepoint"


class FrameKind(Enum):
    MAIN = auto()
    SUB = auto()


class NavType(Enum):
    LINK = auto()
    TYPED = auto()
    FORM = auto()
    BACK_FORWARD = auto()
    RELOAD = auto()
    REDIRECT = auto()
    OTHER = auto()


class PageKind(Enum):
    SERVICE = auto()
    POPUP = auto()
    BLANK_CHECK = auto()
    UTILITY = auto()


class UtilityPurpose(Enum):
    SIGN_OUT = auto()
    ORG_LOOKUP = auto()
    DOWNLOAD = auto()  # ADR-0018: fetches a file of the organisation for the right-click Download


class LinkDownload(Enum):
    """ADR-0018: what the right-click Download does with a link."""

    FILE = auto()  # the organisation's file: its download address, fetched on a hidden helper page
    FOLDER = auto()  # the organisation's folder: opened in its OneDrive or SharePoint tab
    NEEDS_ORG = auto()  # a SharePoint link while the organisation is unknown: say how to learn it
    PLAIN = auto()  # anything else: what the link points to


class PopupPhase(Enum):
    BLANK = auto()
    SIGNIN_COMMITTED = auto()
    CLOSED = auto()


class NavDecisionKind(Enum):
    ALLOW = auto()
    BLOCK = auto()
    OPEN_IN_BROWSER = auto()
    OPEN_IN_SERVICE = auto()
    COMPOSE_MAIL = auto()
    SIGN_OUT = auto()  # a service page's own "Sign out": the app runs its full sign-out instead


class WindowDecisionKind(Enum):
    OPEN_POPUP = auto()
    OPEN_IN_BROWSER = auto()
    OPEN_IN_SERVICE = auto()
    COMPOSE_MAIL = auto()
    BLOCK = auto()


class PermissionType(Enum):
    MIC = "mic"
    CAMERA = "camera"
    SCREEN = "screen"
    NOTIFICATIONS = "notifications"
    CLIPBOARD_RW = "clipboard_rw"
    IDLE = "idle"
    GEOLOCATION = "geolocation"
    OTHER = "other"


class PermDecisionKind(Enum):
    GRANT = auto()
    DENY = auto()
    ASK = auto()


class SignInState(Enum):
    UNKNOWN = auto()
    SIGNED_OUT = auto()
    SIGNING_IN = auto()
    SIGNED_IN = auto()
    EXPIRED = auto()


class LoadResult(Enum):
    OK = auto()
    NETWORK_ERROR = auto()
    OTHER_ERROR = auto()


class WsActionKind(Enum):
    LOAD = auto()
    RESUME = auto()
    SHOW = auto()
    SUSPEND = auto()
    UNLOAD = auto()
    SHOW_OFFLINE = auto()
    OFFER_ORG = auto()
    CLOSE_POPUPS = auto()


class AuditType(Enum):
    NAV_BLOCKED = auto()
    LINK_TO_BROWSER = auto()
    MAIL_COMPOSE = auto()
    POPUP_CLOSED = auto()
    PERM_GRANTED = auto()
    PERM_DENIED = auto()
    PERM_REVOKED = auto()
    CERT_ERROR = auto()
    SIGNIN_STATE = auto()
    SIGNOUT = auto()
    WIPE = auto()
    DOWNLOAD_SAVED = auto()
    DOWNLOAD_REFUSED = auto()
    DOWNLOAD_CANCELLED = auto()
    ORG_CONFIRMED = auto()
    ORG_REJECTED = auto()
    STARTUP_CHECK = auto()
    ENV_REMOVED = auto()
    SECURITY_KEY_PROMPT = auto()
    ENGINE_DIALOG_DENIED = auto()
    SETTINGS_CHANGED = auto()
    CRASH = auto()


class MessageKey(Enum):
    BLOCKED_LINK = auto()
    OFFLINE = auto()
    SANDBOX_MISSING = auto()
    SCREENSHARE_UNAVAILABLE = auto()
    KEY_UNREACHABLE = auto()
    PIN_WRONG = auto()
    PIN_BLOCKED = auto()
    KEY_TIMEOUT = auto()
    KEY_NOT_REGISTERED = auto()
    WIPE_FAILED = auto()
    WIPE_NOT_DONE = auto()
    SIGNOUT_SERVER_FAILED = auto()
    DANGEROUS_FILE = auto()
    CERT_ERROR = auto()
    ORG_CONFIRM = auto()
    ORG_NOT_FOUND = auto()
    LINK_NOT_DOWNLOADED = auto()
    DOWNLOAD_NEEDS_ORG = auto()
    UPDATE_AVAILABLE = auto()
    CRASH_REPORT = auto()
    BROWSER_FAILED = auto()
    DOWNLOAD_FAILED = auto()
    STARTUP_FAILED = auto()
    SAVE_FAILED = auto()
    SIGNOUT_RESTART_FAILED = auto()
    SCALE_CHANGED = auto()
    SNAP_ACCESS_OFF = auto()


# ---------------------------------------------------------------- 0.3 errors
class DomainError(Exception):
    """Base of all domain errors. Messages carry a code only, never raw input (D-067)."""

    code = "domain_error"

    def __init__(self, code: str | None = None) -> None:
        super().__init__(code or self.code)


class InvalidUrl(DomainError):
    code = "invalid_url"


class HandoffRejected(DomainError):
    code = "handoff_rejected"


class InvalidMailto(DomainError):
    code = "invalid_mailto"


class UnknownService(DomainError):
    code = "unknown_service"


class NotOrganisationRedirect(DomainError):
    code = "not_organisation_redirect"


class UnsafePath(DomainError):
    code = "unsafe_path"


class UnknownMessage(DomainError):
    code = "unknown_message"


# ---------------------------------------------------------------- 0.2 values
def _hidden(scheme: str, host: str) -> str:
    return f"{scheme}://{host}/…" if host else f"{scheme}:…"


@dataclass(frozen=True, slots=True)
class NormalizedUrl:
    scheme: str
    host: str
    port: int
    path: str
    query: str = ""
    fragment: str = ""

    def __repr__(self) -> str:
        return f"NormalizedUrl({_hidden(self.scheme, self.host)})"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class Origin:
    scheme: str
    host: str
    port: int

    def __str__(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    def __repr__(self) -> str:
        return f"Origin({self.scheme}://{self.host})"


@dataclass(frozen=True, slots=True)
class OrgHosts:
    site_host: str
    my_host: str

    def __repr__(self) -> str:  # organisation name is personal data (D-067)
        return "OrgHosts(<redacted>)"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class MailFields:
    to: tuple[str, ...] = ()
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    subject: str = ""
    body: str = ""

    def __repr__(self) -> str:
        return (
            f"MailFields(to={len(self.to)}, cc={len(self.cc)}, bcc={len(self.bcc)}, "
            f"subject={len(self.subject)}ch, body={len(self.body)}ch)"
        )

    __str__ = __repr__


def _url_hint(raw: str) -> str:
    """Scheme + host of a raw URL string for repr; never path, query or fragment."""
    scheme, sep, rest = raw.partition(":")
    if not sep:
        return "<?>"
    if not rest.startswith("//"):
        return _hidden(scheme[:16], "")
    authority = rest[2:].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    host = authority.rsplit("@", 1)[-1]
    return _hidden(scheme[:16], host[:253])


@dataclass(frozen=True, slots=True)
class NavigationEvent:
    url: str
    frame: FrameKind
    nav_type: NavType
    user_initiated: bool

    def __repr__(self) -> str:
        return (
            f"NavigationEvent({_url_hint(self.url)}, {self.frame.name}, {self.nav_type.name}, "
            f"user={self.user_initiated})"
        )

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class NewWindowEvent:
    url: str
    user_initiated: bool

    def __repr__(self) -> str:
        return f"NewWindowEvent({_url_hint(self.url)}, user={self.user_initiated})"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class CommitEvent:
    url: str
    frame: FrameKind

    def __repr__(self) -> str:
        return f"CommitEvent({_url_hint(self.url)}, {self.frame.name})"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class NavContext:
    org_hosts: OrgHosts | None
    office_in_app: bool
    now: float  # monotonic seconds, for token expiry (D-068 B3) — required, never defaulted


@dataclass(frozen=True, slots=True)
class NavState:
    """Main-frame navigation state of one page (D-065 B4/B5)."""

    page_kind: PageKind
    service: ServiceId | None = None
    purpose: UtilityPurpose | None = None
    opener: ServiceId | None = None
    chain_click: bool = False
    chain_app_started: bool = False
    signin_session: bool = False
    pending_app_url: NormalizedUrl | None = None
    pending_handoff_url: NormalizedUrl | None = None
    token_set_at: float | None = None  # D-068 B3: monotonic time the pending token was set
    handoff_arrival: bool = False  # D-068 B2: current chain arrived through a hand-off token
    chain_signin_allowed: bool = False  # an allowed sign-in navigation happened in this chain
    chain_own_hop: bool = False  # an ALLOWed step to the page's own service host happened in this chain
    last_main_nav_type: NavType | None = None
    committed_host: str | None = None
    popup_phase: PopupPhase | None = None
    chain_host: str | None = None  # host of the last ALLOWed main-frame step of this chain (D-100 review)
    chain_left_ms: bool = False  # this chain started on, or passed through, a non-Microsoft-sign-in page


@dataclass(frozen=True, slots=True)
class AuditIntent:
    etype: AuditType
    service: ServiceId | None = None
    scheme: str | None = None
    host: str | None = None
    detail: PermissionType | None = None


@dataclass(frozen=True, slots=True)
class AuditEvent:
    etype: AuditType
    service: ServiceId | None
    scheme: str | None
    host: str | None
    detail: PermissionType | None
    time_utc: str


@dataclass(frozen=True, slots=True)
class NavDecision:
    kind: NavDecisionKind
    target_service: ServiceId | None = None
    url: str | None = None
    mail: MailFields | None = None

    def __repr__(self) -> str:
        hint = _url_hint(self.url) if self.url else None
        return f"NavDecision({self.kind.name}, {self.target_service}, {hint}, {self.mail!r})"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class NavResult:
    decision: NavDecision
    state: NavState
    parsed: NormalizedUrl | None = None
    org_candidate: NormalizedUrl | None = None
    audit: tuple[AuditIntent, ...] = ()


@dataclass(frozen=True, slots=True)
class WindowResult:
    kind: WindowDecisionKind
    url: str | None = None
    target_service: ServiceId | None = None
    mail: MailFields | None = None
    popup_state: NavState | None = None
    audit: tuple[AuditIntent, ...] = ()

    def __repr__(self) -> str:
        hint = _url_hint(self.url) if self.url else None
        return f"WindowResult({self.kind.name}, {hint}, {self.target_service})"

    __str__ = __repr__


@dataclass(frozen=True, slots=True)
class PermissionRequest:
    origin: Origin
    ptype: PermissionType
    hidden: bool = False  # D-068 B4: page not currently shown


@dataclass(frozen=True, slots=True)
class PermResult:
    kind: PermDecisionKind
    may_remember: bool = False
    audit: tuple[AuditIntent, ...] = ()


@dataclass(frozen=True, slots=True)
class RememberedPermissions:
    entries: frozenset[tuple[Origin, PermissionType, bool]] = frozenset()


@dataclass(frozen=True, slots=True)
class CommitObservation:
    service: ServiceId | None
    page_kind: PageKind
    url: NormalizedUrl
    on_signin_path: bool
    app_started: bool


@dataclass(frozen=True, slots=True)
class ServiceSlot:
    enabled: bool = True
    visible: bool = True
    loaded: bool = False
    discarded: bool = False
    offline: bool = False
    last_shown: float | None = None


@dataclass(frozen=True, slots=True)
class Workspace:
    slots: Mapping[ServiceId, ServiceSlot] = field(default_factory=dict)
    active: ServiceId | None = None
    suspend_delay_s: int = 600
    org_confirmed: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "slots", MappingProxyType(dict(self.slots)))


@dataclass(frozen=True, slots=True)
class WsAction:
    kind: WsActionKind
    service: ServiceId


@dataclass(frozen=True, slots=True)
class RedactedText:
    """Only constructed by ``audev.redact_text`` (FN-AUD-04)."""

    text: str


@dataclass(frozen=True, slots=True)
class Settings:
    visible: frozenset[ServiceId] = frozenset(ServiceId)
    suspend_delay_s: int = 600
    notifications: bool = True
    office_in_app: bool = True
    autostart: bool = False
    start_minimised: bool = False
    update_opt_in: bool | None = None
    tab_bar: str = "fixed"  # "fixed" | "autohide" (D-086)


@dataclass(frozen=True, slots=True)
class AppPaths:
    data: str
    config: str
    cache: str
    state: str
    runtime: str
    profile: str
    staging: str
    settings_file: str
    profile_state_file: str
    audit_dir: str
    crash_dir: str
    wipe_marker: str
    lock_file: str
    link_socket: str  # a second launch hands a Teams link to the running app here (D-101)
    codec_file: str  # Cisco's OpenH264, downloaded only when turned on in the snap (ADR-0020)


@dataclass(frozen=True, slots=True)
class UserMessage:
    title: str
    what: str
    why: str
    action: str
    help_anchor: str | None = None


@dataclass(frozen=True, slots=True)
class SuffixEntry:
    suffix: str
    justification: str
    scope: str = "subframe"


@dataclass(frozen=True, slots=True)
class SignInConfig:
    hosts: frozenset[str]
    paths: tuple[str, ...]
    authorize_paths: tuple[str, ...]
    consent_path_segments: frozenset[str]
    consent_prompt_tokens: frozenset[str]
    first_party_client_ids: frozenset[str]
    sign_out_url: str


@dataclass(frozen=True, slots=True)
class ServiceDefinition:
    id: ServiceId
    name: str
    icon_key: str
    start_url: str
    hosts: frozenset[str]
    subframe_hosts: frozenset[str]
    permission_origins: frozenset[Origin]
    needs_org: bool
    may_suspend: bool


@dataclass(frozen=True, slots=True)
class Catalogue:
    services: Mapping[ServiceId, ServiceDefinition]
    signin: SignInConfig
    browser_only: tuple[tuple[str, str], ...]
    suffixes: tuple[SuffixEntry, ...]
    suffix_denylist: frozenset[str]
    compose_template: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "services", MappingProxyType(dict(self.services)))
