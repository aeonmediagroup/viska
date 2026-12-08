"""QML-facing model management: curated list, download/remove, GPU status.

The single Models dialog is where users see the curated catalog (grouped
by language), watch download progress and assign models to languages —
no Hugging Face navigation required (S5-7).
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
from collections.abc import Collection
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.cuda_runtime import CudaRuntimeStatus, probe_cuda_runtime
from viska.core.engines.manager import EngineManager
from viska.core.engines.nvidia import nvidia_setup_command
from viska.core.gpu import detect_acceleration, detect_gpu
from viska.core.languages import LANGUAGE_NAMES
from viska.core.models.catalog import Catalog, CatalogModel, current_platform, load_catalog
from viska.core.models.downloader import DownloadManager
from viska.core.models.registry import (
    external_runtime_dir,
    is_installed,
    model_path,
    models_dir,
    sidecar_path,
)
from viska.core.onboarding import recommended_cohere_id
from viska.core.runtimes import (
    runtime_for_model,
    runtime_installed,
    runtime_model,
    runtime_ready_for,
    runtimes_dir,
)
from viska.core.settings import SettingsService
from viska.core.sysinfo import system_ram_gb

log = logging.getLogger("viska.models")

# Download states during which a model (and the runtime it needs) is on its way.
_ACTIVE_STATES = ("queued", "preparing", "downloading", "verifying")


def _group(model: CatalogModel) -> str:
    if model.languages == ("multi",):
        return "multi"
    return model.languages[0] if len(model.languages) == 1 else "multi"


def _auto_assign_cohere(
    settings: SettingsService, model: CatalogModel, catalog: Catalog | None
) -> None:
    """Cohere replaces Whisper for the favourite languages it speaks, nothing else.

    A favourite language keeps a deliberate non-Whisper choice (another Cohere
    model, a cloud-style external model); other languages are only filled when
    empty. Swedish, Russian and auto are not Cohere languages and stay untouched.
    """
    catalog = catalog if catalog is not None else load_catalog()
    favorites = settings.language_favorites_value()
    assigned: list[str] = []
    for code in model.languages:
        if code in ("sv", "ru", "auto"):
            continue
        current = settings.language_model_for(code)
        if current == model.id:
            continue
        replace = not current
        if not replace and code in favorites:
            existing = catalog.by_id(current)
            replace = existing is None or existing.engine in ("whispercpp", "fasterwhisper")
        if replace:
            settings.set_language_model(code, model.id)
            assigned.append(code)
    if assigned:
        log.info("cohere_assigned model=%s languages=%s", model.id, ",".join(assigned))


def auto_assign_language(
    settings: SettingsService, model: CatalogModel, catalog: Catalog | None = None
) -> None:
    """Keep legacy assignments, though multilingual models work without them."""
    if model.engine == "cohere":
        _auto_assign_cohere(settings, model, catalog)
        return
    codes = ("sv", "en", "auto") if "multi" in model.languages else model.languages
    for code in codes:
        if not settings.language_model_for(code):
            settings.set_language_model(code, model.id)


# Engine-neutral names: the section header already states the language and
# the engine is an advanced detail, so "(svenska, faster-whisper)" is noise.
_NAME_SUFFIX = re.compile(r"\s*\([^)]*\)\s*$")
_ENGINE_WORDS = re.compile(r"\s+(CT2|Q5)\b")
# The one multilingual model offered by default; the rest sit under "Show all".
_DEFAULT_MULTILINGUAL = "whisper-large-v3-turbo-ggml-q5"


def display_name(model: CatalogModel) -> str:
    return _ENGINE_WORDS.sub("", _NAME_SUFFIX.sub("", model.name)).strip()


def group_order(favorites: list[str]) -> dict[str, int]:
    """Specialist groups for the user's languages first, then multilingual."""
    order: dict[str, int] = {}
    for code in favorites:
        if code in ("sv", "en") and code not in order:
            order[code] = len(order)
    order["multi"] = len(order)
    for code in ("sv", "en"):
        order.setdefault(code, len(order))
    return order


def is_featured(
    model: CatalogModel,
    favorites: list[str],
    installed: bool,
    nvidia_ready: bool,
) -> bool:
    """Whether a model belongs in the default, uncluttered list."""
    if installed or not model.downloadable:
        return True
    if model.engine == "cohere":
        return any(code in model.languages for code in favorites)
    group = _group(model)
    wants_multilingual = any(code not in ("sv", "en") for code in favorites)
    if model.engine == "fasterwhisper":
        # CT2 builds matter for NVIDIA GPUs; elsewhere GGML is the better pick.
        return nvidia_ready and (group in favorites or group == "multi")
    if group == "multi":
        return model.id == _DEFAULT_MULTILINGUAL or (
            wants_multilingual and model.tier == "large"
        )
    if group not in favorites:
        return False
    if model.recommended:
        return True
    # A larger Swedish specialist is worth showing on Apple Silicon (Metal).
    return group == "sv" and sys.platform == "darwin" and model.tier == "medium"


def _display_mb(byte_count: int) -> float:
    mb = byte_count / 1_000_000
    return round(mb, 1) if mb < 10 else round(mb)


class ModelsController(QObject):
    rowsChanged = Signal()
    progressChanged = Signal(str)
    accelerationChanged = Signal()

    def __init__(
        self,
        settings: SettingsService,
        downloads: DownloadManager,
        ui_language: str = "en",
        parent: QObject | None = None,
        engines: EngineManager | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._downloads = downloads
        # Loaded engines are unloaded before the files they run from are deleted.
        self._engines = engines
        self._ui_language = ui_language
        self._catalog = load_catalog()
        settings.languageFavoritesChanged.connect(self.refresh)
        settings.languageModelsChanged.connect(self.refresh)
        self._recommended_cohere_id = recommended_cohere_id(
            system_ram_gb(), current_platform(), os.cpu_count() or 1
        )
        self._progress: dict[str, float] = {}  # model id → 0..1 while downloading
        self._progress_bytes: dict[str, int] = {}
        self._progress_totals: dict[str, int] = {}
        self._progress_ticks: dict[str, tuple[int, int]] = {}
        self._states: dict[str, str] = {}
        # Last download error per model id (a runtime failure belongs to the model's row).
        self._failures: dict[str, str] = {}
        self._cuda_status = probe_cuda_runtime()
        self._accelerator_status = detect_acceleration()
        downloads.progressChanged.connect(self._on_progress)
        downloads.stateChanged.connect(self._on_state)
        downloads.downloadFinished.connect(self._on_finished)
        downloads.downloadFailed.connect(self._on_failed)
        self._ensure_cohere_runtimes()

    def _ensure_cohere_runtimes(self) -> None:
        """Fetch a missing runtime for an installed Cohere model (after a pin bump)."""
        directory = self._dir()
        for model in self._catalog.models:
            if model.engine != "cohere" or not is_installed(model, directory):
                continue
            pin = runtime_for_model(model)
            if pin is not None and not runtime_installed(pin, directory):
                self._downloads.enqueue(runtime_model(pin))

    def _usable(self, model: CatalogModel) -> bool:
        """Weights installed and, for a Cohere model, its runtime as well."""
        directory = self._dir()
        return is_installed(model, directory) and runtime_ready_for(model, directory)

    def _on_finished(self, model_id: str) -> None:
        model = self._catalog.by_id(model_id)
        # A Cohere model without its runtime cannot dictate: Whisper keeps the languages.
        if model is not None and self._usable(model):
            self._failures.pop(model_id, None)
            auto_assign_language(self._settings, model, self._catalog)
        self.refresh()

    def _on_failed(self, model_id: str, error: str) -> None:
        self._failures[model_id] = error
        self.refresh()

    def _dir(self):
        return models_dir(self._settings.models_dir_value())

    def _dependency_hint(self, model: CatalogModel) -> str:
        if not model.downloadable and not is_installed(model, self._dir()):
            return self.tr(
                "This model uses an optional local NVIDIA runtime. Install it "
                "under your user account with:\n\n%1"
            ).replace("%1", nvidia_setup_command(model))
        if model.engine != "nemotron" or find_spec("sherpa_onnx") is not None:
            return ""
        return self.tr(
            "Nemotron requires the optional sherpa-onnx runtime. Install the "
            "Viska package that includes Nemotron support, or in a source "
            'install run: pip install "viska[nemotron]".'
        )

    # -- download plumbing -------------------------------------------------

    def _on_progress(self, model_id: str, received: int, total: int) -> None:
        # Throttle: per-chunk emits rebuilt the whole QML model thousands of
        # times for big files and froze the indicator (Kubuntu field test).
        received = max(0, int(received))
        total = max(0, int(total))
        progress = min(received / total, 1.0) if total else 0.0
        tick = int(progress * 1000) if total else 0  # 0.1% precision
        byte_tick = received // (1024 * 1024)  # also repaint at each MiB
        marker = (tick, byte_tick)
        if self._progress_ticks.get(model_id) == marker:
            return
        self._progress_ticks[model_id] = marker
        self._progress[model_id] = progress
        self._progress_bytes[model_id] = received
        self._progress_totals[model_id] = total
        self.progressChanged.emit(model_id)

    def _on_state(self, model_id: str, state: str, detail: str) -> None:
        self._states[model_id] = f"{state}: {detail}" if detail else state
        if state == "done" and model_id in self._failures:
            model = self._catalog.by_id(model_id)
            if model is not None and not self._usable(model):
                # The weights arrived but the runtime did not: keep saying why.
                self._states[model_id] = f"failed: {self._failures[model_id]}"
        if state in ("done", "failed", "canceled"):
            self._progress.pop(model_id, None)
            self._progress_bytes.pop(model_id, None)
            self._progress_totals.pop(model_id, None)
            self._progress_ticks.pop(model_id, None)
        self.rowsChanged.emit()

    @Slot(str)
    def download(self, model_id: str) -> None:
        model = self._catalog.by_id(model_id)
        if (
            model is not None
            and model.downloadable
            and not self._dependency_hint(model)
            and not self._usable(model)
        ):
            self._failures.pop(model_id, None)
            if not self._downloads.enqueue(model):
                return
            # Show the indicator immediately — the worker's own QUEUED
            # signal arrives a beat later.
            self._states[model_id] = "queued"
            self.rowsChanged.emit()

    @Slot(str)
    def cancel(self, model_id: str) -> None:
        self._downloads.cancel(model_id)

    @Slot(str)
    def remove(self, model_id: str) -> None:
        model = self._catalog.by_id(model_id)
        if model is None:
            return
        if model.engine == "cohere":
            self._unload_cohere_engines((model.id,))
        target = (
            external_runtime_dir(model)
            if not model.downloadable
            else model_path(model, self._dir())
        )
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink(missing_ok=True)
            sidecar_path(model, self._dir()).unlink(missing_ok=True)
        except OSError:
            pass
        if model.engine == "cohere":
            self._remove_unused_runtimes()
        self.refresh()

    def _unload_cohere_engines(self, model_ids: Collection[str]) -> None:
        """Stop the CrispASR child of every loaded engine that runs one of these models."""
        if self._engines is None or not model_ids:
            return
        wanted = frozenset(model_ids)
        self._engines.invalidate(
            lambda key: len(key) > 1 and key[0] == "local" and key[1] in wanted
        )

    def _is_downloading(self, model_id: str) -> bool:
        return self._states.get(model_id, "").split(":")[0] in _ACTIVE_STATES

    def _remove_unused_runtimes(self) -> None:
        """Delete the CrispASR runtimes once no Cohere model needs them.

        A Cohere model that is installed, queued or being downloaded needs its runtime.
        """
        directory = self._dir()
        cohere = [m for m in self._catalog.models if m.engine == "cohere"]
        if any(is_installed(m, directory) or self._is_downloading(m.id) for m in cohere):
            return
        root = runtimes_dir(directory)
        if not root.is_dir():
            return
        self._unload_cohere_engines([m.id for m in cohere])
        for entry in root.iterdir():
            if not entry.name.startswith("crispasr-"):
                continue
            try:
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                pass

    @Slot()
    def refresh(self) -> None:
        self.rowsChanged.emit()

    @Slot()
    def refreshAcceleration(self) -> None:
        """Re-run native accelerator probes after an optional setup change."""
        self._cuda_status = probe_cuda_runtime()
        detect_acceleration.cache_clear()
        detect_gpu.cache_clear()
        self._accelerator_status = detect_acceleration()
        self.accelerationChanged.emit()

    @Slot(result=bool)
    def copyNvidiaSetupCommand(self) -> bool:
        from viska.core.inject.backends import set_clipboard

        return set_clipboard(self._get_nvidia_setup_command())

    # -- QML data -----------------------------------------------------------

    def _model_acceleration(self, model: CatalogModel) -> tuple[str, bool, bool]:
        """Return display label, active state and detected state for one card."""
        status = self._accelerator_status
        requested = self._settings.stt_device_value()
        if model.engine == "fasterwhisper":
            active = self._cuda_status.cuda_ready and requested in ("auto", "cuda")
            label = "NVIDIA CUDA · CT2" if active else "CPU · CT2"
            return label, active, bool(self._cuda_status.gpu_names)
        if model.engine == "cohere":
            # CrispASR's bundled runtime uses Metal on Apple Silicon and the CPU
            # everywhere else; it never uses Viska's Vulkan or CUDA paths.
            if status.profile == "apple-metal":
                return (
                    "Apple Metal · GGML",
                    status.active and requested != "cpu",
                    (status.state == "detected"),
                )
            return "CPU · GGML", False, False
        if model.engine != "whispercpp":
            return "", False, False
        if status.profile == "apple-metal":
            return (
                "Apple Metal · GGML",
                status.active and requested in ("auto", "metal"),
                (status.state == "detected"),
            )
        if status.profile == "vulkan":
            label = "Vulkan · GGML"
            if status.device_name:
                label += f" · {status.device_name}"
            return (
                label,
                status.active and requested in ("auto", "vulkan"),
                (status.state == "detected"),
            )
        return "CPU · GGML", False, False

    def _get_rows(self) -> list[dict[str, Any]]:
        directory = self._dir()
        favorites = self._settings.language_favorites_value()
        rows: list[dict[str, Any]] = []
        for model in self._catalog.models:
            accelerator_label, accelerator_active, accelerator_detected = self._model_acceleration(
                model
            )
            state_raw = self._states.get(model.id, "")
            # Derived from the download state, NOT from progress arrival —
            # the bar must appear the instant the user clicks Download
            # (field feedback: "no downloading indicator").
            downloading = state_raw.split(":")[0] in _ACTIVE_STATES
            weights_installed = is_installed(model, directory)
            # A Cohere model whose runtime is missing is not usable: the row offers
            # Download, which then fetches only the runtime.
            installed = weights_installed and runtime_ready_for(model, directory)
            received = self._progress_bytes.get(model.id, 0)
            total = self._progress_totals.get(model.id, 0)
            progress = self._progress.get(model.id, 0.0)
            rows.append(
                {
                    "id": model.id,
                    "name": model.name,
                    "displayName": display_name(model),
                    "tier": model.tier,
                    "speedLabel": self._speed_label(model),
                    "sizeLabel": self._size_label(model.size_bytes),
                    "recommendedLabel": self._recommended_label(model, favorites),
                    "featured": is_featured(
                        model, favorites, weights_installed, self._cuda_status.cuda_ready
                    ),
                    "languages": list(model.languages),
                    "group": _group(model),
                    "blurb": model.blurb_for(self._ui_language),
                    "sizeMb": round(model.size_bytes / 1e6),
                    "recommended": model.recommended,
                    # Green means this exact model/runtime can use an active
                    # accelerator now. Capability without the native backend
                    # is intentionally not painted green.
                    "gpu": accelerator_active,
                    "gpuActive": accelerator_active,
                    "gpuDetected": accelerator_detected,
                    "acceleratorLabel": accelerator_label,
                    "ct2": model.engine == "fasterwhisper",
                    "downloadable": model.downloadable,
                    "external": not model.downloadable,
                    "installed": installed,
                    "downloading": downloading,
                    "progress": progress,
                    "progressKnown": total > 0 and received > 0,
                    "progressPercent": progress * 100,
                    "progressReceivedMb": _display_mb(received),
                    "progressTotalMb": _display_mb(total),
                    "state": state_raw,
                    "failed": state_raw.startswith(("failed", "canceled")),
                    "dependencyHint": self._dependency_hint(model),
                    # Cohere takes no vocabulary or prompt; the UI says so.
                    "vocabulary": model.engine != "cohere",
                    "recommendedHere": model.id == self._recommended_cohere_id,
                }
            )
        # Group first so each section header appears exactly once (a
        # ListView section only spans consecutive rows); within a group,
        # installed and recommended models lead, then size.
        order = group_order(favorites)
        rows.sort(key=lambda r: (
            order.get(r["group"], len(order)),
            not r["installed"], not r["recommended"], r["sizeMb"],
        ))
        return rows

    def _speed_label(self, model: CatalogModel) -> str:
        labels = {
            "tiny": self.tr("Fastest"),
            "base": self.tr("Fast"),
            "small": self.tr("Balanced"),
            "medium": self.tr("Accurate"),
            "large": self.tr("Most accurate"),
        }
        label = labels.get(model.tier, "")
        if "turbo" in model.id and label:
            label = self.tr("Most accurate, faster")
        return label

    def _size_label(self, byte_count: int) -> str:
        if byte_count <= 0:
            return ""
        if byte_count < 1_000_000_000:
            return self.tr("%1 MB").replace("%1", str(round(byte_count / 1e6)))
        return self.tr("%1 GB").replace("%1", f"{byte_count / 1e9:.1f}")

    def _recommended_label(self, model: CatalogModel, favorites: list[str]) -> str:
        cohere = self._catalog.by_id(self._recommended_cohere_id)
        cohere_codes = set(cohere.languages) if cohere is not None else set()
        if model.engine == "cohere":
            if model.id == self._recommended_cohere_id and cohere_codes.intersection(favorites):
                return self.tr("Recommended for this computer")
            return ""
        group = _group(model)
        if model.recommended and group in favorites:
            if group == "sv":
                return self.tr("Recommended for Swedish")
            if group == "en" and "en" not in cohere_codes:
                return self.tr("Recommended for English")
        # Whisper stays the pick for languages Cohere does not speak, and for "auto".
        if model.id == _DEFAULT_MULTILINGUAL and any(
            code not in ("sv", "en") and code not in cohere_codes for code in favorites
        ):
            return self.tr("Recommended for other languages")
        return ""

    @Slot(str)
    def setUiLanguage(self, language: str) -> None:
        """Re-translate blurbs after a live UI-language switch."""
        if language and language != self._ui_language:
            self._ui_language = language
            self.refresh()

    rows = Property("QVariantList", _get_rows, notify=rowsChanged)  # type: ignore[arg-type]

    def _get_recommended_cohere_id(self) -> str:
        return self._recommended_cohere_id

    recommendedCohereId = Property(str, _get_recommended_cohere_id, constant=True)

    def _get_vocabulary_unsupported(self) -> list[str]:
        """Favourite languages whose assigned model is an installed Cohere model."""
        directory = self._dir()
        names: list[str] = []
        for code in self._settings.language_favorites_value():
            assigned = self._catalog.by_id(self._settings.language_model_for(code))
            if (
                assigned is not None
                and assigned.engine == "cohere"
                and is_installed(assigned, directory)
            ):
                names.append(LANGUAGE_NAMES.get(code, code))
        return names

    vocabularyUnsupported = Property(
        "QVariantList", _get_vocabulary_unsupported, notify=rowsChanged  # type: ignore[arg-type]
    )

    def _get_gpu_summary(self) -> str:
        status = self._cuda_status
        gpu_name = status.gpu_names[0] if status.gpu_names else "NVIDIA GPU"
        if status.cuda_ready:
            compute = ", ".join(status.supported_compute_types)
            return (
                self.tr("NVIDIA acceleration ready: %1 via CTranslate2 (%2).")
                .replace("%1", gpu_name)
                .replace("%2", compute)
            )
        acceleration = self._accelerator_status
        if acceleration.profile == "apple-metal":
            state = (
                self.tr("ready")
                if acceleration.active
                else self.tr("detected, backend unavailable")
            )
            return (
                self.tr("Apple Metal %1 for GGML models (%2).")
                .replace("%1", state)
                .replace("%2", acceleration.device_name)
            )
        if acceleration.profile == "vulkan":
            state = (
                self.tr("ready")
                if acceleration.active
                else self.tr("detected, backend unavailable")
            )
            return (
                self.tr("Vulkan %1 for GGML models (%2).")
                .replace("%1", state)
                .replace("%2", acceleration.device_name)
            )
        if status.system == "Linux" and status.gpu_names:
            return self.tr(
                "NVIDIA GPU detected: %1. The optional Viska CUDA runtime is not ready yet."
            ).replace("%1", gpu_name)
        legacy = detect_gpu()
        if legacy.kind == "cuda":
            return self.tr("NVIDIA GPU detected: %1").replace("%1", legacy.detail)
        if legacy.kind == "vulkan":
            return self.tr("Vulkan GPU detected — %1").replace("%1", legacy.fix_hint)
        return legacy.detail + (f" — {legacy.fix_hint}" if legacy.fix_hint else "")

    def _get_gpu_kind(self) -> str:
        if self._accelerator_status.profile == "apple-metal":
            return "metal"
        if self._cuda_status.cuda_ready:
            return "cuda"
        return "vulkan" if self._accelerator_status.profile == "vulkan" else "none"

    def _get_accelerator_profile(self) -> str:
        return self._accelerator_status.profile

    def _get_accelerator_state(self) -> str:
        return self._accelerator_status.state

    def _get_accelerator_detail(self) -> str:
        return self._accelerator_status.detail

    def _get_nvidia_state(self) -> str:
        return self._cuda_status.state

    def _get_nvidia_ready(self) -> bool:
        return self._cuda_status.cuda_ready

    def _get_nvidia_setup_available(self) -> bool:
        return Path("/usr/bin/viska-gpu-setup").is_file()

    def _get_nvidia_setup_command(self) -> str:
        return "sudo viska-gpu-setup install"

    def _get_nvidia_action(self) -> str:
        status: CudaRuntimeStatus = self._cuda_status
        if status.cuda_ready:
            return self.tr(
                "Choose a faster-whisper CT2 model below and leave the "
                "transcription device on Auto."
            )
        if status.system != "Linux":
            return self.tr(
                "The guided NVIDIA accelerator is available in the Linux Debian package."
            )
        if not status.gpu_names:
            return self.tr(
                "Install the NVIDIA driver through your Linux distribution first. "
                "Viska never changes GPU drivers."
            )
        if self._get_nvidia_setup_available():
            return self.tr(
                "Copy and run the fixed setup command in a terminal. It installs "
                "CUDA libraries only inside Viska."
            )
        return self.tr(
            "Install the current Viska Debian package to get the guided NVIDIA setup helper."
        )

    def _get_nvidia_detail(self) -> str:
        return self._cuda_status.detail

    gpuSummary = Property(str, _get_gpu_summary, notify=accelerationChanged)
    gpuKind = Property(str, _get_gpu_kind, notify=accelerationChanged)
    acceleratorProfile = Property(str, _get_accelerator_profile, notify=accelerationChanged)
    acceleratorState = Property(str, _get_accelerator_state, notify=accelerationChanged)
    acceleratorDetail = Property(str, _get_accelerator_detail, notify=accelerationChanged)
    nvidiaState = Property(str, _get_nvidia_state, notify=accelerationChanged)
    nvidiaReady = Property(bool, _get_nvidia_ready, notify=accelerationChanged)
    nvidiaSetupAvailable = Property(bool, _get_nvidia_setup_available, constant=True)
    nvidiaSetupCommand = Property(str, _get_nvidia_setup_command, constant=True)
    nvidiaAction = Property(str, _get_nvidia_action, notify=accelerationChanged)
    nvidiaDetail = Property(str, _get_nvidia_detail, notify=accelerationChanged)
