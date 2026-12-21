"""M365 Linux: unofficial Microsoft 365 desktop application for Linux."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("m365linux")  # one source: pyproject.toml, via the installed package
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0.0.0"

# Crash reports open a pre-filled issue here (the user sees and confirms the text first, D-099).
PROJECT_URL = "https://github.com/rootnaut/m365linux"
# Opt-in update check (D-079): a plain "X.Y.Z" file on main; the notice links to the latest release.
VERSION_URL = "https://raw.githubusercontent.com/rootnaut/m365linux/main/VERSION"
RELEASES_URL = f"{PROJECT_URL}/releases/latest"
