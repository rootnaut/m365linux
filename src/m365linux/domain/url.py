"""MOD-URL — URL normaliser (FN-URL-01…09). All functions are stateless helpers (ADR-0014).

We rely on the engine's canonical (UTS-46, percent-encoded) form and reject anything
that is not canonical instead of trying to repair it (CS-10).
"""

from __future__ import annotations

import ipaddress
import re
import unicodedata
from urllib.parse import quote, unquote

from m365linux.domain.types import (
    HandoffRejected,
    InvalidMailto,
    InvalidUrl,
    MailFields,
    NormalizedUrl,
    OrgHosts,
    Origin,
    ServiceId,
)

MAX_URL = 2048  # hand-off, mailto and compose limit (FR-F7-23)
MAX_PARSE_URL = 32768  # sign-in URLs are long (security review 2026-11-07); Office's add-in frame reached 10 KB
MAX_HANDOFF_URL = 8192  # the longest link ever handed to the browser (Teams Safe Links)
# Teams opens every chat link through its Safe Links page on these hosts; the wrapped link plus Teams'
# context runs past MAX_URL, and handing the page itself over keeps Microsoft's link check in the browser.
SAFE_LINKS_HOSTS = frozenset({"teams.public.onecdn.static.microsoft", "statics.teams.cdn.office.net"})
DEFAULT_PORTS = {"https": 443, "http": 80, "wss": 443, "ws": 80}
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.\-]*$")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?$")
_ALLOWED_SCHEMES = frozenset({"http", "https", "mailto"})
# RFC 3986 unreserved + reserved; '%' kept so existing escapes are not double-encoded.
_URI_SAFE = "-._~:/?#[]@!$&'()*+,;=%"


def _bad_char(c: str) -> bool:
    o = ord(c)
    return o < 0x21 or 0x7F <= o <= 0x9F or c == "\\"


def _valid_host(host: str) -> str:
    if not host or "%" in host or not host.isascii():
        raise InvalidUrl
    if host.startswith("["):
        if not host.endswith("]"):
            raise InvalidUrl
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError as e:
            raise InvalidUrl from e
        return host.lower()
    host = host.lower()
    if host.endswith("."):
        host = host[:-1]
    if not host or len(host) > 253:
        raise InvalidUrl
    for label in host.split("."):
        if not _LABEL_RE.match(label):  # also rejects empty labels ("..") and '_'
            raise InvalidUrl
    return host


def parse_url(raw: str) -> NormalizedUrl:
    """FN-URL-01. Any problem raises ``InvalidUrl``."""
    try:
        return _parse(raw)
    except InvalidUrl:
        raise
    except Exception as e:  # map every internal error (spec)
        raise InvalidUrl from e


def _parse(raw: str) -> NormalizedUrl:
    if not isinstance(raw, str) or len(raw) > MAX_PARSE_URL or not raw.isascii() or any(_bad_char(c) for c in raw):
        raise InvalidUrl
    if raw in ("about:blank", "about:srcdoc"):
        return NormalizedUrl("about", "", 0, raw[6:])
    scheme, sep, rest = raw.partition(":")
    if not sep or not _SCHEME_RE.match(scheme) or scheme == "about":
        raise InvalidUrl
    if scheme == "mailto":
        rest, _, fragment = rest.partition("#")
        path, _, query = rest.partition("?")
        return NormalizedUrl("mailto", "", 0, path, query, fragment)
    if not rest.startswith("//"):
        raise InvalidUrl  # missing host (data:, javascript:, blob:, …)
    rest = rest[2:]
    end = len(rest)
    for ch in "/?#":
        i = rest.find(ch)
        if i != -1:
            end = min(end, i)
    authority, tail = rest[:end], rest[end:]
    if "@" in authority:
        raise InvalidUrl
    port_text = ""
    if authority.startswith("["):
        close = authority.find("]")
        if close == -1:
            raise InvalidUrl
        host_text, after = authority[: close + 1], authority[close + 1 :]
        if after:
            if not after.startswith(":"):
                raise InvalidUrl
            port_text = after[1:]
            if not port_text:
                raise InvalidUrl
    else:
        host_text, colon, port_text = authority.partition(":")
        if colon and not port_text:
            raise InvalidUrl
    host = _valid_host(host_text)
    if port_text:
        if not port_text.isdigit() or not port_text.isascii():
            raise InvalidUrl
        port = int(port_text)
        if not 0 < port <= 65535:
            raise InvalidUrl
    else:
        port = DEFAULT_PORTS.get(scheme, 0)
    tail, _, fragment = tail.partition("#")
    path, _, query = tail.partition("?")
    if not path and scheme in ("http", "https"):
        path = "/"
    # Canonical URLs from the engine never contain dot segments; reject them (fail closed).
    if any(seg in (".", "..") for seg in path.split("/")):
        raise InvalidUrl
    return NormalizedUrl(scheme, host, port, path, query, fragment)


def host_in(url: NormalizedUrl, hosts: frozenset[str]) -> bool:
    """FN-URL-02: exact host membership only."""
    return url.host in hosts


def is_allowed_scheme(url: NormalizedUrl) -> bool:
    """FN-URL-03."""
    return url.scheme in _ALLOWED_SCHEMES


def is_secure_default(url: NormalizedUrl | Origin) -> bool:
    """FN-URL-09."""
    return url.scheme == "https" and url.port == 443


def path_segments(path: str) -> tuple[str, ...]:
    """Percent-decoded, case-folded, non-empty path segments (split before decoding)."""
    return tuple(unquote(s).casefold() for s in path.split("/") if s)


def query_params(query: str) -> list[tuple[str, str]]:
    """Split on ``&`` and ``=`` **before** decoding; names case-folded (FN-CAT-11, FN-URL-04)."""
    out: list[tuple[str, str]] = []
    if not query:
        return out
    for part in query.split("&"):
        if not part:
            continue
        name, _, value = part.partition("=")
        out.append((unquote(name.replace("+", " ")).casefold(), unquote(value.replace("+", " "))))
    return out


# ---------------------------------------------------------------- mailto
_ADDR_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)+$"
)
_STRIP_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co"})


def strip_controls(text: str) -> str:
    return "".join(c for c in text if unicodedata.category(c) not in _STRIP_CATEGORIES)


def _addresses(value: str) -> list[str]:
    out = []
    for piece in value.split(","):
        addr = strip_controls(unquote(piece)).strip()
        if not addr:
            continue
        if len(addr) > 254 or not _ADDR_RE.match(addr):
            raise InvalidMailto
        out.append(addr)
    return out


def parse_mailto(raw: str) -> MailFields:
    """FN-URL-04."""
    if not isinstance(raw, str) or len(raw) > MAX_URL or not raw.startswith("mailto:"):
        raise InvalidMailto
    rest = raw[len("mailto:") :].partition("#")[0]
    addr_part, _, query = rest.partition("?")
    to: list[str] = []
    cc: list[str] = []
    bcc: list[str] = []
    subject: str | None = None
    body: str | None = None
    for piece in addr_part.split(","):
        to.extend(_addresses(piece))
    for name, value in query_params(query):
        if name == "to":
            to.extend(_addresses(value))
        elif name == "cc":
            cc.extend(_addresses(value))
        elif name == "bcc":
            bcc.extend(_addresses(value))
        elif name == "subject" and subject is None:
            subject = strip_controls(value)
        elif name == "body" and body is None:
            body = strip_controls(value)
    subject = subject or ""
    body = body or ""
    if len(to) + len(cc) + len(bcc) > 20 or len(subject) > 255 or len(body) > 2000:
        raise InvalidMailto
    return MailFields(tuple(to), tuple(cc), tuple(bcc), subject, body)


def build_compose_url(template: str, mail: MailFields) -> str:
    """FN-URL-05: placeholder substitution; every field encoded with no safe characters."""
    values = {
        "{to}": ",".join(mail.to),
        "{cc}": ",".join(mail.cc),
        "{bcc}": ",".join(mail.bcc),
        "{subject}": mail.subject,
        "{body}": mail.body,
    }
    out = template
    for key, value in values.items():
        out = out.replace(key, quote(value, safe=""))  # braces get encoded → no re-substitution
    if len(out) > MAX_URL:
        raise InvalidMailto
    return out


def sanitize_for_handoff(url: NormalizedUrl) -> str:
    """FN-URL-06: re-serialise an http(s) URL for the system browser."""
    if url.scheme not in ("http", "https"):
        raise HandoffRejected
    port = "" if url.port == DEFAULT_PORTS[url.scheme] else f":{url.port}"
    out = f"{url.scheme}://{url.host}{port}{quote(url.path, safe=_URI_SAFE.replace('?', '').replace('#', ''))}"
    if url.query:
        out += "?" + quote(url.query, safe=_URI_SAFE.replace("#", ""))
    if url.fragment:
        out += "#" + quote(url.fragment, safe=_URI_SAFE)
    if len(out) > (MAX_HANDOFF_URL if url.scheme == "https" and url.host in SAFE_LINKS_HOSTS else MAX_URL):
        raise HandoffRejected
    return out


def safe_links_target(url: NormalizedUrl) -> NormalizedUrl | None:
    """The link inside Teams' Safe Links page (``…/safelinks/…/atp-safelinks.html?url=<link>``), or None."""
    if not is_secure_default(url) or url.host not in SAFE_LINKS_HOSTS or "safelinks" not in path_segments(url.path):
        return None
    raw = next((v for k, v in query_params(url.query) if k == "url"), "")
    try:  # re-encode: a file name with spaces or accents decodes to text the strict parser refuses
        return parse_url(quote(raw, safe=_URI_SAFE)) if raw else None
    except InvalidUrl:
        return None


def serialise(u: NormalizedUrl) -> str:
    """[helper] Exact inverse of ``parse_url`` for an already-normalised URL (the URL the app loads
    is the URL its token was set for, by construction). Raises ``InvalidUrl`` above the parse limit."""
    if not u.host:  # about:blank and other host-less URLs
        out = f"{u.scheme}:{u.path}"
    else:
        port = "" if DEFAULT_PORTS.get(u.scheme) == u.port else f":{u.port}"
        out = f"{u.scheme}://{u.host}{port}{u.path}"
    if u.query:
        out += "?" + u.query
    if u.fragment:
        out += "#" + u.fragment
    if parse_url(out) != u:
        raise InvalidUrl
    return out


# Document markers: SharePoint sharing-link markers [Known] and file extensions.
# Exact markers are confirmed in SPIKE-001 round 2 (R8-1).
_MARKERS = {":w:": ServiceId.WORD, ":x:": ServiceId.EXCEL, ":p:": ServiceId.POWERPOINT}
_EXTENSIONS = {
    "docx": ServiceId.WORD, "doc": ServiceId.WORD, "docm": ServiceId.WORD,
    "xlsx": ServiceId.EXCEL, "xls": ServiceId.EXCEL, "xlsm": ServiceId.EXCEL,
    "pptx": ServiceId.POWERPOINT, "ppt": ServiceId.POWERPOINT, "pptm": ServiceId.POWERPOINT,
}  # fmt: skip


def document_service(url: NormalizedUrl, org: OrgHosts | None) -> ServiceId | None:
    """FN-URL-07."""
    if org is None or not is_secure_default(url) or url.host not in (org.site_host, org.my_host):
        return None
    segs = path_segments(url.path)
    if segs and segs[0] in _MARKERS:
        return _MARKERS[segs[0]]
    if segs:
        ext = segs[-1].rpartition(".")[2] if "." in segs[-1] else ""
        if ext in _EXTENSIONS:
            return _EXTENSIONS[ext]
    for name, value in query_params(url.query):
        if name in ("file", "sourcedoc") and "." in value:
            ext = value.rpartition(".")[2].casefold()
            if ext in _EXTENSIONS:
                return _EXTENSIONS[ext]
    return None


_OFFICE_SCHEMES = {"ms-word": ServiceId.WORD, "ms-excel": ServiceId.EXCEL, "ms-powerpoint": ServiceId.POWERPOINT}


def office_protocol_target(raw: str) -> NormalizedUrl | None:
    """The file in an Office "Open in Desktop App" link (``ms-excel:ofe|…|u|<file address>``), or None."""
    scheme, colon, rest = raw.partition(":")
    if not colon or scheme.casefold() not in _OFFICE_SCHEMES:
        return None
    rest = re.sub("%7c", "|", rest, flags=re.IGNORECASE)  # the engine reports the separators encoded
    _, found, address = rest.rpartition("|u|")
    address = address.partition("|")[0]
    if not found or not address:
        return None
    try:  # re-encode, as for Safe Links: a file name with spaces decodes to text the strict parser refuses
        return parse_url(quote(address, safe=_URI_SAFE))
    except InvalidUrl:
        return None


def is_download_page(url: NormalizedUrl, org: OrgHosts | None) -> bool:
    """The organisation's own SharePoint download page (``…/_layouts/15/download.aspx``): it sends a file."""
    if org is None or not is_secure_default(url) or url.host not in (org.site_host, org.my_host):
        return False
    segs = path_segments(url.path)
    return segs[-3:] == ("_layouts", "15", "download.aspx")


_SHARING_RE = re.compile(r"^:([a-z]):$")
_GUID_RE = re.compile(r"^\{?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\}?$", re.IGNORECASE)
_SITE_ROOTS = ("sites", "teams", "personal")


def sharing_kind(url: NormalizedUrl) -> str | None:
    """The letter of a SharePoint sharing-link marker (``/:p:/…`` → ``p``; ``f`` is a folder), or None."""
    segs = path_segments(url.path)
    m = _SHARING_RE.match(segs[0]) if segs else None
    return m.group(1) if m else None


def download_address(url: NormalizedUrl, org: OrgHosts | None) -> NormalizedUrl | None:
    """FN-URL-09 (ADR-0018): the address that makes the organisation's SharePoint send this file itself, or None."""
    if org is None or not is_secure_default(url) or url.host not in (org.site_host, org.my_host):
        return None
    origin = f"https://{url.host}"
    kind = sharing_kind(url)
    raw = [s for s in url.path.split("/") if s]  # as written: the same segments as path_segments, not decoded
    segs = path_segments(url.path)
    if kind == "f":
        return None
    if kind is not None:  # a sharing link sends the file for download=1 (web=1 asks for the viewer)
        drop = ("web", "download")
        keep = [p for p in url.query.split("&") if p and unquote(p.partition("=")[0]).casefold() not in drop]
        target = f"{origin}{url.path}?{'&'.join([*keep, 'download=1'])}"
    elif "_layouts" in segs:  # a document page (Doc.aspx, WopiFrame.aspx …): the file by its id
        ids = [v for n, v in query_params(url.query) if n == "sourcedoc"]
        m = _GUID_RE.match(ids[0]) if ids else None
        if m is None:
            return None
        site = "".join(s + "/" for s in raw[: segs.index("_layouts")])
        target = f"{origin}/{site}_layouts/15/download.aspx?UniqueId={m.group(1)}"
    elif segs and "." in segs[-1] and segs[-1].rpartition(".")[2] != "aspx":  # a file in a library, not a page
        site = "".join(s + "/" for s in raw[:2]) if len(raw) > 2 and segs[0] in _SITE_ROOTS else ""
        target = f"{origin}/{site}_layouts/15/download.aspx?SourceUrl={quote(unquote(url.path), safe='/')}"
    else:
        return None
    try:
        return parse_url(target)
    except Exception:
        return None


def parse_origin(raw: str) -> Origin:
    """FN-URL-08: origin string from the engine; no path, query or fragment."""
    u = parse_url(raw)
    if u.scheme not in ("http", "https") or u.query or u.fragment:
        raise InvalidUrl
    tail = raw.split("//", 1)[1]
    if "/" in tail and tail[tail.index("/") :] != "/":
        raise InvalidUrl
    return Origin(u.scheme, u.host, u.port)
