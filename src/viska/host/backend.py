"""Bridges host requests to the shared EngineManager (host mode, B2).

The host serves *the same engine instances* as the GUI's own dictation: a
request leases the engine with ``Priority.REMOTE`` from the one manager, so a
model the GUI already loaded is not loaded twice and local dictation always
goes before remote requests on a busy engine. Transcription runs in a worker
thread, never on the event loop. Neither audio nor text is logged.

Language to model (``host_models`` setting, ``{}`` = suggest):

* ``sv`` / ``en`` use the configured model, else the hardware suggestion
  (see ``host.models``), which prefers installed models.
* ``auto`` (or an omitted language) means Whisper detects the language. It uses
  the model configured for ``auto``, else the ``sv`` model: the service is
  built for Swedish and KB-Whisper detects English fine.
* any other language uses its configured model, else the ``auto`` model.
* a chosen model that is not installed is ``ModelNotInstalled`` (protocol code
  ``model_not_installed``); nothing is ever downloaded on demand.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from viska.core.audio import TARGET_RATE
from viska.core.engines.base import TranscribeResult, drop_edge_hallucinations
from viska.core.engines.longform import _transcribe_with_long_form_chunks
from viska.core.engines.manager import (
    EngineCancelled,
    EngineManager,
    Priority,
    local_engine_key,
)
from viska.core.models.catalog import Catalog, CatalogModel, load_catalog
from viska.core.models.registry import is_installed, models_dir
from viska.core.settings import SettingsService
from viska.host.executors import GPU, IO, run
from viska.host.models import (
    WHISPER_ENGINES,
    HostGpuInfo,
    probe_host_gpu,
    suggest_host_models,
)

log = logging.getLogger("viska.host")


class ModelNotInstalled(Exception):
    """The model chosen for a request is unknown or not installed."""

    def __init__(self, model_id: str, language: str | None = None) -> None:
        super().__init__(f"model not installed: {model_id}")
        self.model_id = model_id
        self.language = language


class HostUnavailable(Exception):
    """The host is shutting down or the engine could not be loaded."""


class HostBackend(Protocol):
    """What the HTTP layer needs. Tests inject a fake."""

    async def ready(self) -> bool: ...

    async def health_info(self) -> dict[str, Any]: ...

    async def models_info(self) -> dict[str, Any]: ...

    async def resolve(self, language: str | None, model: str | None) -> str:
        """The catalog model id serving this request. Raises ModelNotInstalled."""
        ...

    async def prewarm(self, model_id: str) -> None: ...

    async def transcribe(self, audio: np.ndarray, language: str | None, model_id: str) -> str:
        """Raises HostUnavailable."""
        ...


class EngineManagerBackend:
    def __init__(
        self,
        engines: EngineManager,
        settings: SettingsService,
        *,
        gpu_info: HostGpuInfo | None = None,
        catalog_loader: Callable[[], Catalog] = load_catalog,
    ) -> None:
        self._engines = engines
        self._settings = settings
        self._gpu = gpu_info
        self._gpu_lock = threading.Lock()
        self._catalog_loader = catalog_loader
        self._stop = threading.Event()
        # The mapping or device changed: drop what remote requests kept warm.
        # (The GUI's own interest is untouched — see EngineManager.withdraw.)
        settings.hostModelsChanged.connect(self._on_mapping_changed)
        settings.sttDeviceChanged.connect(self._on_mapping_changed)
        self._connected = True
        self._vad_lock = threading.Lock()
        self._vad: Any = None
        self._vad_created = False

    # -- lifecycle -----------------------------------------------------------

    def _on_mapping_changed(self, *_args: object) -> None:
        self._engines.withdraw(Priority.REMOTE)

    def close(self) -> None:
        """Cancel waiting requests and release the host's interest in engines."""
        self._stop.set()
        self._engines.withdraw(Priority.REMOTE)
        if not self._connected:
            return
        self._connected = False
        for signal, slot in (
            (self._settings.hostModelsChanged, self._on_mapping_changed),
            (self._settings.sttDeviceChanged, self._on_mapping_changed),
        ):
            with contextlib.suppress(RuntimeError, TypeError):
                signal.disconnect(slot)

    # -- catalog and mapping (blocking helpers, run off the event loop) ---------

    def _host_gpu(self) -> HostGpuInfo:
        with self._gpu_lock:
            if self._gpu is None:
                self._gpu = probe_host_gpu()
            return self._gpu

    def _directory(self) -> Any:
        return models_dir(self._settings.models_dir_value())

    def _installed_ids(self, catalog: Catalog) -> set[str]:
        directory = self._directory()
        return {m.id for m in catalog.models if is_installed(m, directory)}

    def _slot_model(self, catalog: Catalog, installed: set[str], slot: str) -> str | None:
        """Model id for a language slot: configured, else the suggestion. None = none."""
        configured = self._settings.host_models_value().get(slot)
        if configured:
            return configured
        suggestion = suggest_host_models(self._host_gpu(), installed, catalog).get(slot)
        return suggestion.model_id if suggestion else None

    def _effective(self, catalog: Catalog, installed: set[str]) -> dict[str, str | None]:
        """The model serving each language slot right now."""
        slots = {"sv": self._slot_model(catalog, installed, "sv")}
        slots["en"] = self._slot_model(catalog, installed, "en")
        slots["auto"] = self._settings.host_models_value().get("auto") or slots["sv"]
        for code, model_id in self._settings.host_models_value().items():
            slots.setdefault(code, model_id)
        return slots

    def _resolve(self, language: str | None, model: str | None) -> str:
        catalog = self._catalog_loader()
        installed = self._installed_ids(catalog)
        if model:
            chosen = catalog.by_id(model)
            if chosen is None or chosen.engine not in WHISPER_ENGINES or model not in installed:
                raise ModelNotInstalled(model, language)
            return model
        slot = language or "auto"
        effective = self._effective(catalog, installed)
        model_id = effective.get(slot) or effective.get("auto")
        if not model_id or model_id not in installed:
            raise ModelNotInstalled(model_id or "", language)
        return model_id

    def _model(self, model_id: str) -> CatalogModel:
        found = self._catalog_loader().by_id(model_id)
        if found is None:
            raise ModelNotInstalled(model_id)
        return found

    def _engine_args(self) -> tuple[int, str, Any]:
        return (
            self._settings.stt_threads_value(),
            self._settings.stt_device_value(),
            self._directory(),
        )

    # -- protocol surface ----------------------------------------------------------

    async def ready(self) -> bool:
        return await run(IO, self._ready)

    def _ready(self) -> bool:
        catalog = self._catalog_loader()
        installed = self._installed_ids(catalog)
        return any(
            model_id in installed for model_id in self._effective(catalog, installed).values()
        )

    async def health_info(self) -> dict[str, Any]:
        return await run(IO, self._health_info)

    def _health_info(self) -> dict[str, Any]:
        catalog = self._catalog_loader()
        installed = self._installed_ids(catalog)
        default_id = self._effective(catalog, installed).get("auto") or ""
        found = catalog.by_id(default_id) if default_id else None
        device = self._host_gpu().kind
        if found is not None:
            threads, dev, directory = self._engine_args()
            engine = self._engines.peek(local_engine_key(found, threads, dev, directory))
            device = getattr(engine, "active_accelerator", device)
        return {
            "model": default_id,
            "device": device,
            "compute_type": found.format if found is not None else "",
            "ready": self._ready(),
        }

    async def models_info(self) -> dict[str, Any]:
        return await run(IO, self._models_info)

    def _models_info(self) -> dict[str, Any]:
        catalog = self._catalog_loader()
        installed = self._installed_ids(catalog)
        loaded = {
            info.key[1]: info
            for info in self._engines.loaded()
            if len(info.key) > 1 and info.key[0] == "local"
        }
        effective = self._effective(catalog, installed)
        served = {code: mid for code, mid in effective.items() if mid}
        models = [
            {
                "id": m.id,
                "name": m.name,
                "engine": m.engine,
                "tier": m.tier,
                "languages": list(m.languages),
                "loaded": m.id in loaded,
                "busy": bool(m.id in loaded and loaded[m.id].busy),
                "languages_served": sorted(c for c, mid in served.items() if mid == m.id),
            }
            for m in catalog.models
            if m.id in installed and m.engine in WHISPER_ENGINES
        ]
        return {
            "models": models,
            "loaded": sorted(loaded),
            "host_models": self._settings.host_models_value(),
            "effective": {code: mid for code, mid in effective.items() if mid in installed},
        }

    async def resolve(self, language: str | None, model: str | None) -> str:
        return await run(IO, self._resolve, language, model)

    async def prewarm(self, model_id: str) -> None:
        """Start loading in the background so the model is warm when audio ends.

        Only transcription runs on the GPU pool: resolving and starting a load are
        quick, and must not queue behind a transcription waiting for its engine.
        """
        await run(IO, self._prewarm, model_id)

    def _prewarm(self, model_id: str) -> None:
        try:
            threads, device, directory = self._engine_args()
            self._engines.prewarm(
                self._model(model_id),
                threads=threads,
                device=device,
                models_dir=directory,
                priority=Priority.REMOTE,
            )
        except (EngineCancelled, ModelNotInstalled):
            pass

    async def transcribe(self, audio: np.ndarray, language: str | None, model_id: str) -> str:
        return await run(GPU, self.transcribe_blocking, audio, language, model_id)

    async def transcribe_segment(
        self, audio: np.ndarray, language: str | None, model_id: str, prompt: str,
    ) -> str:
        return await run(GPU, self.transcribe_blocking, audio, language, model_id, prompt)

    def transcribe_blocking(self, audio: np.ndarray, language: str | None, model_id: str,
                            prompt: str = "") -> str:
        cancelled = self._stop.is_set
        started = time.perf_counter()
        lease = None
        try:
            model = self._model(model_id)
            trimmed = self._trim_edges(audio, cancelled)
            if trimmed is None:
                return ""  # no speech at all
            threads, device, directory = self._engine_args()
            lease = self._engines.acquire(
                model,
                threads=threads,
                device=device,
                models_dir=directory,
                priority=Priority.REMOTE,
                cancelled=cancelled,
            )

            @contextlib.contextmanager
            def inference():
                with lease.inference(cancelled=cancelled):
                    if lease.engine.id == "fasterwhisper":
                        lease.engine.initial_prompt = prompt
                    try:
                        yield
                    finally:
                        if lease.engine.id == "fasterwhisper":
                            lease.engine.initial_prompt = ""

            result, chunks = _transcribe_with_long_form_chunks(
                lease.engine, trimmed, language or "auto", inference=inference,
            )
            if self._settings.filter_subtitle_phrases_value():
                kept = drop_edge_hallucinations(result.segments)
                result = TranscribeResult(segments=kept, language=result.language)
            log.info(
                "host_transcription model=%s audio_seconds=%.2f load_seconds=%.2f "
                "wait_seconds=%.2f pipeline_seconds=%.2f chunks=%d",
                model_id,
                audio.size / TARGET_RATE,
                lease.load_seconds,
                lease.wait_seconds,
                time.perf_counter() - started,
                chunks,
            )
            return result.text
        except EngineCancelled as exc:
            raise HostUnavailable("host is shutting down") from exc
        except ModelNotInstalled:
            raise
        except Exception as exc:
            # EngineUnavailable and friends: never echo paths or text to the client.
            log.error("host_transcription_failed error=%s", type(exc).__name__)
            raise HostUnavailable("model failed to load") from exc
        finally:
            if lease is not None:
                lease.release()

    def _trim_edges(self, audio: np.ndarray, cancelled: Callable[[], bool]) -> np.ndarray | None:
        """Trim outer silence like the GUI does (VAD setting). None = no speech."""
        if not self._settings.vad_enabled_value():
            return audio
        from viska.core.vad import create_silero_vad, trim_silence_edges

        with self._vad_lock:
            if not self._vad_created:
                self._vad = create_silero_vad()
                self._vad_created = True
            trimmed, _detector = trim_silence_edges(audio, self._vad, cancelled=cancelled)
        if cancelled():
            raise EngineCancelled
        return trimmed
