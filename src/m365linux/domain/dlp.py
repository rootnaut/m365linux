"""MOD-DLP — download policy (FN-DLP-01…04)."""

from __future__ import annotations

import os.path
import unicodedata

from m365linux.domain.types import LinkDownload, NormalizedUrl, OrgHosts, ServiceId, UnsafePath
from m365linux.domain.url import download_address, is_secure_default, safe_links_target, sharing_kind

# FR-F8-04
DANGEROUS_EXTENSIONS = frozenset({
    "desktop", "sh", "bash", "zsh", "fish", "csh", "ksh", "run", "bin", "appimage", "so", "service",
    "flatpakref", "flatpakrepo", "jar", "py", "pl", "deb", "rpm", "exe", "msi", "bat", "cmd", "ps1",
    "js", "vbs", "html", "htm", "xhtml", "svg",
    "pyz", "pyw", "mht", "mhtml", "shtml", "hta", "scr", "com", "wsf", "lnk", "reg", "apk", "snap",
})  # fmt: skip
HELPER_DOWNLOAD_TIMEOUT_S = 60.0  # ADR-0018: a helper page that got no file by then gives up
_DROP = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})
MAX_NAME_BYTES = 200


def admit_download(page_service: ServiceId | None) -> bool:
    """FN-DLP-01: only downloads started by a known service page (CON-14)."""
    return isinstance(page_service, ServiceId)


def link_download(url: NormalizedUrl, org: OrgHosts | None) -> tuple[LinkDownload, NormalizedUrl]:
    """FN-DLP-05 (ADR-0018): what the right-click Download does with a link; inside Teams' Safe Links page, its link."""
    u = safe_links_target(url) or url
    address = download_address(u, org)
    if address is not None:
        return LinkDownload.FILE, address
    kind = sharing_kind(u)
    if kind == "f" and org is not None and is_secure_default(u) and u.host in (org.site_host, org.my_host):
        return LinkDownload.FOLDER, u
    if kind is not None and org is None:
        return LinkDownload.NEEDS_ORG, u
    return LinkDownload.PLAIN, url


def clean_filename(name: object) -> str:
    """FN-DLP-02 [helper]."""
    if not isinstance(name, str):
        return "download"
    name = unicodedata.normalize("NFC", name)
    name = "".join(c for c in name if c != "\x00" and unicodedata.category(c) not in _DROP)
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = name.lstrip(".").strip()
    if name in ("", ".", ".."):
        return "download"
    if len(name.encode()) > MAX_NAME_BYTES:
        stem, dot, ext = name.rpartition(".")
        if not dot or len(ext.encode()) > 20:
            stem, ext, dot = name, "", ""
        budget = MAX_NAME_BYTES - len((dot + ext).encode())
        cut = stem.encode()[:budget].decode(errors="ignore")
        name = (cut + dot + ext) or "download"
    return name


def is_dangerous(name: str) -> bool:
    """FN-DLP-03 [helper]: the last extension decides (``x.pdf.sh`` is dangerous)."""
    name = name.rstrip(". ")  # "run.sh." / "run.sh " behave like "run.sh" on many tools
    if "." not in name:
        return False
    return name.rpartition(".")[2].casefold() in DANGEROUS_EXTENSIONS


def target_path(folder_real: str, name: str, exists: bool, is_symlink: bool) -> tuple[str, bool]:
    """FN-DLP-04: containment check; never follows symlinks."""
    if not os.path.isabs(folder_real) or not name or "/" in name or name in (".", ".."):
        raise UnsafePath
    folder = os.path.normpath(folder_real)
    path = os.path.normpath(os.path.join(folder, name))
    if os.path.dirname(path) != folder:
        raise UnsafePath
    if is_symlink:
        raise UnsafePath
    return path, exists


def staging_dir(staging_root: str, request_id: int) -> str:
    """D-067: one staging subfolder per download request."""
    if isinstance(request_id, bool) or not isinstance(request_id, int) or request_id < 0:
        raise UnsafePath
    return os.path.join(os.path.normpath(staging_root), f"req-{request_id}")


def is_inside(root: str, path: str) -> bool:
    """D-067: the staged path must be under the staging root (checked before every move)."""
    root = os.path.normpath(root)
    path = os.path.normpath(path)
    return os.path.isabs(path) and os.path.commonpath([root, path]) == root and path != root
