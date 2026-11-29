"""MOD-TENANT — organisation hosts (FN-TEN-01…02)."""

from __future__ import annotations

import re

from m365linux.domain.catalogue import ORG_MY_SUFFIX, ORG_SITE_SUFFIX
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


def validate_org_hosts(site_host: object, my_host: object) -> OrgHosts | None:
    """FN-TEN-02 [helper]: stored values are re-derived; any mismatch → None."""
    if not isinstance(site_host, str) or not isinstance(my_host, str):
        return None
    label = _label_of_my_host(my_host)
    if label is None or site_host != f"{label}{_SITE_SUFFIX}":
        return None
    return OrgHosts(site_host=site_host, my_host=my_host)
