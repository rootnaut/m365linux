"""The update check reads VERSION on main: it must always equal the package version in pyproject.toml."""

import pathlib
import tomllib

from m365linux.app.services import parse_version

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_version_file_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    text = (ROOT / "VERSION").read_text()
    assert text == project + "\n"
    assert parse_version(text) is not None  # the format the app's update check accepts
