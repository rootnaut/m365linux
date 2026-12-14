"""MOD-TENANT — organisation hosts (FN-TEN-01…03)."""

from __future__ import annotations

import re

from m365linux.domain.catalogue import (
    LAUNCHER_HOSTS,
    NOT_ORG_SUFFIXES,
    ORG_MY_SUFFIX,
    ORG_SITE_SUFFIX,
    SIGNIN_HOSTS,
    service_for_url,
)
from m365linux.domain.types import NormalizedUrl, NotOrganisationRedirect, OrgHosts
from m365linux.domain.url import is_secure_default

_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?$")
_MY_SUFFIX = ORG_MY_SUFFIX
_SITE_SUFFIX = ORG_SITE_SUFFIX


def _label_of_my_host(host: str) -> str | None:
    if not host.endswith(_MY_SUFFIX):
        return None
    label = host[: -len(_MY_SUFFIX)]
    if "." in label or not _LABEL.match(label):
        return None
    return label


def derive_org_hosts(redirect: NormalizedUrl) -> OrgHosts:
    """FN-TEN-01: only ``https://<label>-my.sharepoint.com`` (port 443) is accepted."""
    if not is_secure_default(redirect):
        raise NotOrganisationRedirect
    label = _label_of_my_host(redirect.host)
    if label is None:
        raise NotOrganisationRedirect
    return OrgHosts(site_host=f"{label}{_SITE_SUFFIX}", my_host=f"{label}{_MY_SUFFIX}")


def _own_address_ok(host: str) -> bool:
    """A plain DNS name outside Microsoft's and the shared hosting domains: no other tenant, no Microsoft
    service and no IP address can be taken for an organisation's own SharePoint address."""
    labels = host.split(".")
    if len(labels) < 2 or not all(_LABEL.match(x) for x in labels) or not labels[-1].isalpha():
        return False
    microsoft = host in SIGNIN_HOSTS or host in LAUNCHER_HOSTS
    return not microsoft and not any(("." + host).endswith(s) for s in NOT_ORG_SUFFIXES)


def own_org_host(url: NormalizedUrl) -> str | None:
    """FN-TEN-03: an organisation's own SharePoint or OneDrive address (``https://sharepoint.contoso.com``,
    port 443), as Microsoft's launcher reports it; None for anything else."""
    if not is_secure_default(url) or service_for_url(url, None) is not None or not _own_address_ok(url.host):
        return None
    return url.host


def validate_org_hosts(site_host: object, my_host: object) -> OrgHosts | None:
    """FN-TEN-02 [helper]: stored values are re-derived; any mismatch → None."""
    if not isinstance(site_host, str) or not isinstance(my_host, str):
        return None
    label = _label_of_my_host(my_host)
    if label is None:  # an organisation's own addresses: both checked, never the same
        ok = site_host != my_host and _own_address_ok(site_host) and _own_address_ok(my_host)
        return OrgHosts(site_host=site_host, my_host=my_host) if ok else None
    if site_host != f"{label}{_SITE_SUFFIX}":
        return None
    return OrgHosts(site_host=site_host, my_host=my_host)
