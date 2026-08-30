"""Test bootstrap: Qt must run headless before anything imports PySide6."""

import os

import platformdirs
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
# Shell QML queries provider key-presence flags during loading. Unit tests
# must neither prompt for macOS Keychain access nor read the user's API keys.
# Secret-wrapper tests explicitly inject their own in-memory backend instead.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"


@pytest.fixture(autouse=True)
def isolated_app_storage(tmp_path, monkeypatch):
    """Never read or write an installed user's history, settings or model cache."""
    for kind in ("config", "data", "cache", "state"):
        directory = tmp_path / kind / "viska"
        monkeypatch.setattr(
            platformdirs, f"user_{kind}_dir", lambda *a, path=directory, **kw: str(path)
        )
