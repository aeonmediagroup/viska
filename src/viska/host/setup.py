"""QML-facing setup helpers for the host settings page (host mode B5).

Everything the page needs besides the server status and the token
(``HostController``): the per-language model picker with GPU-based
suggestions and downloads through the ordinary model downloader, publishing
on the tailnet with ``tailscale serve``, the background service, and a short
description of the proofreading provider. Slow work (subprocesses, the
service manager, nvidia-smi) runs in worker threads; results come back as
signals. Registered as ``hostSetup``. Codes from the Qt-free modules are
translated here. No secret passes through this object.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core import secrets
from viska.core.models.catalog import Catalog, CatalogModel, load_catalog
from viska.core.models.controller import display_name
from viska.core.models.registry import is_installed, models_dir
from viska.core.settings import SettingsService
from viska.host import service as service_mod
from viska.host.local_service import probe_host_service
from viska.host.models import (
    SUGGESTED_LANGUAGES,
    HostGpuInfo,
    picker_candidates,
    probe_host_gpu,
    suggest_host_models,
)
from viska.host.proofread import LOCAL_OLLAMA_ID, OLLAMA_CLOUD_ID, resolve_target
from viska.host.tailscale import (
    DNS_ADMIN_URL,
    OPERATOR_COMMAND,
    Tailscale,
    TailscaleResult,
)

log = logging.getLogger("viska.host")

LINGER_COMMAND = "loginctl enable-linger $USER"
SERVICE_START_WAIT_S = 12.0

Spawn = Callable[[Callable[[], None]], None]


def _spawn_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="viska-host-setup", daemon=True).start()


def gpu_label(gpu: HostGpuInfo) -> str:
    """Device and memory for display: "NVIDIA GeForce RTX 5090 · 32 GB"."""
    parts: list[str] = []
    if gpu.name:
        parts.append(gpu.name)
    if gpu.kind == "cuda" and gpu.vram_mb:
        parts.append(f"{round(gpu.vram_mb / 1024)} GB")
    elif gpu.kind == "metal" and gpu.ram_gb:
        parts.append(f"{round(gpu.ram_gb)} GB")
    return " · ".join(parts)


class HostSetupController(QObject):
    modelsChanged = Signal()
    downloadProgressChanged = Signal()
    hardwareChanged = Signal()
    tailscaleChanged = Signal()
    serviceChanged = Signal()
    proofreadChanged = Signal()
    _restartHost = Signal()  # worker thread -> GUI thread

    def __init__(
        self,
        settings: SettingsService,
        models: Any = None,  # ModelsController: download() and its progress signals
        host: Any = None,  # HostController: stopped/restarted around the service
        parent: QObject | None = None,
        *,
        tailscale: Tailscale | None = None,
        gpu_probe: Callable[[], HostGpuInfo] = probe_host_gpu,
        catalog_loader: Callable[[], Catalog] = load_catalog,
        service: Any = service_mod,
        service_probe: Callable[[int], Any] = probe_host_service,
        clipboard: Callable[[str], bool] | None = None,
        spawn: Spawn = _spawn_thread,
        platform: str = sys.platform,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._models = models
        self._host = host
        self._tailscale = tailscale or Tailscale()
        self._gpu_probe = gpu_probe
        self._catalog_loader = catalog_loader
        self._service = service
        self._service_probe = service_probe
        self._clipboard = clipboard
        self._spawn = spawn
        self._platform = platform
        self._gpu: HostGpuInfo | None = None
        self._rows: dict[str, list[dict[str, Any]]] = {}
        self._choices: dict[str, str] = {}
        self._progress: dict[str, float] = {}
        self._public_url = ""
        self._ts_busy = False
        self._ts_code = ""
        self._ts_message = ""
        self._ts_installed = True
        self._ts_help_url = ""
        self._ts_detail = ""
        self._svc_status = "unknown"  # unknown | unsupported | not_installed | stopped | running
        self._svc_busy = False
        self._svc_message = ""
        self._restartHost.connect(self._start_host)
        if models is not None:
            models.rowsChanged.connect(self._on_downloads_changed)
            models.progressChanged.connect(self._on_progress)
        settings.hostModelsChanged.connect(self.refreshModels)
        settings.hostPortChanged.connect(lambda _port: self.refreshTailscale())
        settings.hostPublicPortChanged.connect(lambda _port: self.refreshTailscale())
        for signal in (
            settings.hostProofreadProviderChanged,
            settings.proofreadProviderChanged,
            settings.proofreadTargetChanged,
        ):
            signal.connect(lambda *_args: self.proofreadChanged.emit())

    # -- models -------------------------------------------------------------------

    def _get_gpu_label(self) -> str:
        if self._gpu is None:
            return ""
        label = gpu_label(self._gpu)
        return label or self.tr("No GPU detected (using the CPU)")

    def _get_rows(self) -> dict[str, Any]:
        return {lang: list(rows) for lang, rows in self._rows.items()}

    def _get_choices(self) -> dict[str, Any]:
        return dict(self._choices)

    def _get_progress(self) -> dict[str, Any]:
        return dict(self._progress)

    def _get_needs_choice(self) -> bool:
        return not self._settings.host_models_value()

    gpuLabel = Property(str, _get_gpu_label, notify=hardwareChanged)
    modelRows = Property("QVariantMap", _get_rows, notify=modelsChanged)  # type: ignore[arg-type]
    modelChoices = Property("QVariantMap", _get_choices, notify=modelsChanged)  # type: ignore[arg-type]
    downloadProgress = Property(
        "QVariantMap", _get_progress, notify=downloadProgressChanged  # type: ignore[arg-type]
    )
    needsModelChoice = Property(bool, _get_needs_choice, notify=modelsChanged)

    def _size_label(self, byte_count: int) -> str:
        if byte_count < 1_000_000_000:
            return self.tr("%1 MB").replace("%1", str(round(byte_count / 1e6)))
        return self.tr("%1 GB").replace("%1", f"{byte_count / 1e9:.1f}")

    def _row(self, model: CatalogModel, installed: bool, suggested: bool) -> dict[str, Any]:
        engine = "CT2" if model.engine == "fasterwhisper" else "ggml"
        marker = self.tr("installed") if installed else self._size_label(model.size_bytes)
        return {
            "id": model.id,
            "text": f"{display_name(model)} · {engine} · {marker}",
            "installed": installed,
            "suggested": suggested,
            "downloadable": model.downloadable,
        }

    @Slot()
    def refreshModels(self) -> None:
        """Rebuild the picker (hardware probe on first use, then cached)."""
        if self._gpu is None:
            self._gpu = self._gpu_probe()
            self.hardwareChanged.emit()
        catalog = self._catalog_loader()
        directory = models_dir(self._settings.models_dir_value())
        installed = {m.id for m in catalog.models if is_installed(m, directory)}
        suggestions = suggest_host_models(self._gpu, installed, catalog)
        configured = self._settings.host_models_value()
        rows: dict[str, list[dict[str, Any]]] = {}
        for language in SUGGESTED_LANGUAGES:
            suggestion = suggestions.get(language)
            suggested_id = suggestion.model_id if suggestion else ""
            rows[language] = [
                self._row(m, m.id in installed, m.id == suggested_id)
                for m in picker_candidates(language, self._gpu, catalog)
            ]
            ids = {row["id"] for row in rows[language]}
            wanted = self._choices.get(language) or configured.get(language) or (
                suggestion.model_id if suggestion else ""
            )
            if wanted in ids:
                self._choices[language] = wanted
            elif rows[language]:
                self._choices[language] = rows[language][0]["id"]
        self._rows = rows
        self.modelsChanged.emit()

    @Slot(str, str)
    def chooseModel(self, language: str, model_id: str) -> None:
        if language in SUGGESTED_LANGUAGES and model_id:
            self._choices[language] = model_id
            self.modelsChanged.emit()

    @Slot()
    def saveModels(self) -> None:
        for language in SUGGESTED_LANGUAGES:
            if self._choices.get(language):
                self._settings.set_host_model(language, self._choices[language])
        self.modelsChanged.emit()

    @Slot(str)
    def downloadModel(self, model_id: str) -> None:
        if self._models is not None:
            self._progress[model_id] = 0.0
            self.downloadProgressChanged.emit()
            self._models.download(model_id)

    def _on_progress(self, model_id: str) -> None:
        rows = self._models.rows if self._models is not None else []
        for row in rows:
            if row["id"] == model_id:
                self._progress[model_id] = float(row.get("progress", 0.0))
        self.downloadProgressChanged.emit()

    def _on_downloads_changed(self) -> None:
        if not self._rows:
            return
        rows = self._models.rows if self._models is not None else []
        active = {r["id"] for r in rows if r.get("downloading")}
        self._progress = {k: v for k, v in self._progress.items() if k in active}
        self.downloadProgressChanged.emit()
        self.refreshModels()

    # -- Tailscale ------------------------------------------------------------------

    def _get_public_url(self) -> str:
        return self._public_url

    def _get_ts_busy(self) -> bool:
        return self._ts_busy

    def _get_ts_message(self) -> str:
        return self._ts_message

    def _get_ts_code(self) -> str:
        return self._ts_code

    def _get_ts_installed(self) -> bool:
        return self._ts_installed

    def _get_ts_detail(self) -> str:
        return self._ts_detail

    def _get_ts_help_url(self) -> str:
        return self._ts_help_url

    publicUrl = Property(str, _get_public_url, notify=tailscaleChanged)
    tailscaleBusy = Property(bool, _get_ts_busy, notify=tailscaleChanged)
    tailscaleMessage = Property(str, _get_ts_message, notify=tailscaleChanged)
    tailscaleCode = Property(str, _get_ts_code, notify=tailscaleChanged)
    tailscaleInstalled = Property(bool, _get_ts_installed, notify=tailscaleChanged)
    tailscaleDetail = Property(str, _get_ts_detail, notify=tailscaleChanged)
    tailscaleHelpUrl = Property(str, _get_ts_help_url, notify=tailscaleChanged)
    operatorCommand = Property(str, lambda self: OPERATOR_COMMAND, constant=True)

    def _tailscale_text(self, code: str) -> str:
        texts = {
            "tool_missing": self.tr(
                "Tailscale was not found. Install it from tailscale.com, sign in and try again."
            ),
            "access_denied": self.tr(
                "Tailscale needs a one-time permission for your user. Run this command in a "
                "terminal, then try again:"
            ),
            "https_disabled": self.tr(
                "HTTPS certificates are not enabled for your tailnet. Enable them on the "
                "DNS page of the Tailscale admin console, then try again."
            ),
            "serve_disabled": self.tr(
                "Tailscale Serve is not enabled for your tailnet. Enable it in the Tailscale "
                "admin console, then try again."
            ),
            "not_connected": self.tr("Tailscale is not connected. Start Tailscale and sign in."),
            "timeout": self.tr("Tailscale did not answer in time. Try again."),
            "no_dns_name": self.tr(
                "The machine name could not be read from Tailscale. Is MagicDNS enabled?"
            ),
        }
        return texts.get(code, self.tr("Tailscale reported an error. Try again."))

    def _set_tailscale(
        self, *, url: str | None = None, code: str = "", help_url: str = "",
        busy: bool | None = None, detail: str = "",
    ) -> None:
        if url is not None:
            self._public_url = url
        if busy is not None:
            self._ts_busy = busy
        self._ts_code = code
        self._ts_detail = detail if code == "port_in_use" else ""
        self._ts_message = self._tailscale_text(code) if code else ""
        if code == "port_in_use":
            self._ts_message = (
                self.tr(
                    "Public port %1 is already used by another Tailscale Serve entry (%2). "
                    "Choose another port, or overwrite it."
                )
                .replace("%1", str(self._settings.host_public_port_value()))
                .replace("%2", detail)
            )
        self._ts_help_url = help_url
        self.tailscaleChanged.emit()

    @staticmethod
    def _help_url(result: TailscaleResult) -> str:
        if result.code == "https_disabled":
            return DNS_ADMIN_URL
        if result.code == "serve_disabled":
            parts = urlsplit(result.detail)
            if parts.scheme == "https" and (parts.hostname or "").endswith("tailscale.com"):
                return result.detail
            return DNS_ADMIN_URL
        return ""

    @Slot()
    def refreshTailscale(self) -> None:
        """Is this host already published? (Survives an app restart.)"""
        port = self._settings.host_port_value()
        public = self._settings.host_public_port_value()

        def work() -> None:
            installed = self._tailscale.available()
            url = self._tailscale.published(port, public) if installed else None
            self._ts_installed = installed
            self._set_tailscale(url=url or "", code="")

        self._spawn(work)

    @Slot()
    def publish(self) -> None:
        self._publish(force=False)

    @Slot()
    def publishOverwrite(self) -> None:
        """Publish although the public port serves something else (explicit confirm)."""
        self._publish(force=True)

    def _publish(self, force: bool) -> None:
        if self._ts_busy:
            return
        port = self._settings.host_port_value()
        public = self._settings.host_public_port_value()
        self._set_tailscale(busy=True)

        def work() -> None:
            result = self._tailscale.publish(port, public, force=force)
            log.info("tailscale_publish ok=%s code=%s", result.ok, result.code)
            self._ts_installed = result.code != "tool_missing"
            self._set_tailscale(
                url=result.url if result.ok else self._public_url,
                code="" if result.ok else result.code,
                help_url=self._help_url(result),
                busy=False,
                detail=result.detail,
            )

        self._spawn(work)

    @Slot()
    def unpublish(self) -> None:
        if self._ts_busy:
            return
        public = self._settings.host_public_port_value()
        self._set_tailscale(busy=True)

        def work() -> None:
            result = self._tailscale.unpublish(public)
            log.info("tailscale_unpublish ok=%s code=%s", result.ok, result.code)
            self._set_tailscale(
                url="" if result.ok else self._public_url,
                code="" if result.ok else result.code,
                help_url=self._help_url(result),
                busy=False,
            )

        self._spawn(work)

    # -- background service ------------------------------------------------------------

    def _get_svc_status(self) -> str:
        return self._svc_status

    def _get_svc_busy(self) -> bool:
        return self._svc_busy

    def _get_svc_message(self) -> str:
        return self._svc_message

    def _get_linger_command(self) -> str:
        return LINGER_COMMAND if self._platform.startswith("linux") else ""

    serviceStatus = Property(str, _get_svc_status, notify=serviceChanged)
    serviceBusy = Property(bool, _get_svc_busy, notify=serviceChanged)
    serviceMessage = Property(str, _get_svc_message, notify=serviceChanged)
    lingerCommand = Property(str, _get_linger_command, constant=True)

    def _service_text(self, code: str) -> str:
        texts = {
            "unsupported": self.tr("A background service is not supported on this system."),
            "not_installed": self.tr("The background service is not installed."),
            "tool_missing": self.tr(
                "The system's service manager (systemd or launchd) was not found."
            ),
            "write_failed": self.tr("The service definition could not be written."),
            "command_failed": self.tr(
                "The service manager reported an error. See the log for details."
            ),
        }
        return texts.get(code, self.tr("The background service could not be changed."))

    def _set_service(self, status: str | None = None, message: str | None = None,
                     busy: bool | None = None) -> None:
        if status is not None:
            self._svc_status = status
        if message is not None:
            self._svc_message = message
        if busy is not None:
            self._svc_busy = busy
        self.serviceChanged.emit()

    def _read_service_status(self) -> str:
        upgrade = getattr(self._service, "upgrade_service_unit", None)
        if upgrade is not None:
            upgrade()
        status = self._service.service_status()
        if not status.supported:
            return "unsupported"
        if not status.installed:
            return "not_installed"
        return "running" if status.active else "stopped"

    @Slot()
    def refreshService(self) -> None:
        self._spawn(lambda: self._set_service(status=self._read_service_status()))

    @Slot(bool)
    def setServiceEnabled(self, enabled: bool) -> None:
        if self._svc_busy:
            return
        if self._host is not None and self._host.running:
            self._host.stop()  # the service takes over the port
        self._set_service(message="", busy=True)

        def work() -> None:
            result = (
                self._service.install_service() if enabled else self._service.uninstall_service()
            )
            log.info("host_service_change enabled=%s code=%s", enabled, result.code)
            if result.ok and enabled:
                self._wait_for_service()
            self._set_service(
                status=self._read_service_status(),
                message="" if result.ok else self._service_text(result.code),
                busy=False,
            )
            self._restartHost.emit()  # detects the service, or serves in-app again

        self._spawn(work)

    @Slot()
    def restartService(self) -> None:
        """Restart the background service (it reads the host token only at start)."""
        if self._svc_busy:
            return
        self._set_service(message="", busy=True)

        def work() -> None:
            result = self._service.restart_service()
            log.info("host_service_restart code=%s", result.code)
            self._set_service(
                status=self._read_service_status(),
                message="" if result.ok else self._service_text(result.code),
                busy=False,
            )

        self._spawn(work)

    def _start_host(self) -> None:
        if self._host is not None and self._settings.host_enabled_value():
            self._host.start()

    def _wait_for_service(self) -> None:
        """Give the new service time to bind the port before the app looks at it."""
        deadline = time.monotonic() + SERVICE_START_WAIT_S
        port = self._settings.host_port_value()
        while time.monotonic() < deadline:
            if self._service_probe(port) is not None:
                return
            time.sleep(0.3)

    # -- proofreading ---------------------------------------------------------------------

    def _get_proofread_summary(self) -> str:
        provider, model = resolve_target(self._settings, lambda account: secrets.get_key(account))
        if provider == OLLAMA_CLOUD_ID:
            name = "Ollama Cloud"
        elif provider == LOCAL_OLLAMA_ID:
            name = self.tr("local Ollama")
        else:
            from viska.core.proofread import PROOFREAD_PROVIDERS

            cls = PROOFREAD_PROVIDERS.get(provider)
            name = cls.name if cls is not None else provider
        if model:
            name = f"{name} ({model})"
        elif provider == OLLAMA_CLOUD_ID:
            from viska.core.proofread.ollama import OllamaCloudProofreader

            name = f"{name} ({OllamaCloudProofreader.default_model})"
        has_key = bool(secrets.get_key(OLLAMA_CLOUD_ID))
        if self._settings.host_proofread_provider_value() == "auto":
            template = (
                self.tr("Automatic → %1 (Ollama Cloud key found)")
                if has_key
                else self.tr("Automatic → %1 (no Ollama Cloud key stored)")
            )
            return template.replace("%1", name) + "."
        text = self.tr("Proofreading uses %1.").replace("%1", name)
        if provider == OLLAMA_CLOUD_ID and not has_key:
            text += " " + self.tr("No Ollama Cloud key is stored: add one under Cloud providers.")
        return text

    proofreadSummary = Property(str, _get_proofread_summary, notify=proofreadChanged)

    # -- helpers ------------------------------------------------------------------------------

    @Slot(str, result=bool)
    def copyText(self, text: str) -> bool:
        """Copy a non-secret hint (a command) to the clipboard."""
        if self._clipboard is not None:
            return self._clipboard(text)
        from viska.core.inject.backends import set_clipboard

        return set_clipboard(text)
