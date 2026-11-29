"""Qt WebEngine needs shared OpenGL contexts set before the QApplication exists."""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def qapp_args():
    return ["m365linux-tests"]


def pytest_configure(config):
    try:
        from PySide6 import QtWebEngineWidgets  # noqa: F401  (must load before QApplication)
        from PySide6.QtCore import QCoreApplication, Qt

        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    except ImportError:
        pass
