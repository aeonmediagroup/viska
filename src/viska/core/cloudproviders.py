"""QML-facing cloud provider management: keys in the keyring, test buttons.

Keys flow UI → keyring → engine; they are never echoed back to QML
(only a has-key flag) and never logged.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core import secrets
from viska.core.engines.cloud import CLOUD_ENGINES

EngineFactory = Callable[[str, str], Any]  # (provider, key) -> engine


def _default_factory(provider: str, key: str) -> Any:
    return CLOUD_ENGINES[provider](key)


class CloudProvidersController(QObject):
    providersChanged = Signal()
    testResult = Signal(str, bool, str)  # provider, ok, message
    keyringStatusChanged = Signal()

    def __init__(
        self,
        engine_factory: EngineFactory | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = engine_factory or _default_factory
        self._available, self._backend_name = secrets.keyring_available()

    def _get_providers(self) -> list[dict[str, object]]:
        rows = []
        for provider_id, cls in CLOUD_ENGINES.items():
            rows.append(
                {
                    "id": provider_id,
                    "name": cls.name,
                    "model": cls.default_model,
                    "hasKey": bool(secrets.get_key(provider_id)),
                }
            )
        return rows

    providers = Property("QVariantList", _get_providers, notify=providersChanged)  # type: ignore[arg-type]

    def _get_keyring_ok(self) -> bool:
        return self._available

    def _get_keyring_backend(self) -> str:
        return self._backend_name

    keyringOk = Property(bool, _get_keyring_ok, notify=keyringStatusChanged)
    keyringBackend = Property(str, _get_keyring_backend, notify=keyringStatusChanged)

    @Slot(str, str)
    def setKey(self, provider: str, key: str) -> None:
        if provider in CLOUD_ENGINES and key.strip():
            secrets.set_key(provider, key.strip())
            self.providersChanged.emit()

    @Slot(str)
    def deleteKey(self, provider: str) -> None:
        secrets.delete_key(provider)
        self.providersChanged.emit()

    @Slot(str)
    def testConnection(self, provider: str) -> None:
        """Async; the result arrives via the testResult signal."""
        key = secrets.get_key(provider)
        if not key:
            self.testResult.emit(provider, False, self.tr("No API key stored"))
            return

        def run() -> None:
            try:
                engine = self._factory(provider, key)
                engine.load()
                try:
                    ok, message = engine.test_connection()
                finally:
                    engine.unload()
            except Exception as exc:
                ok, message = False, str(exc)
            self.testResult.emit(provider, ok, message)

        threading.Thread(target=run, name=f"viska-test-{provider}", daemon=True).start()
