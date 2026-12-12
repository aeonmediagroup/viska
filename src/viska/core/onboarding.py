"""Onboarding: recommend a model from RAM + dictation languages, download it, finish.

Swedish alone → kb-whisper (small as the default per the roadmap); languages Cohere
covers → Cohere; everything else → multilingual Whisper. RAM decides the tier so weak
machines get something that actually runs.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.models.catalog import Catalog, CatalogModel, current_platform, load_catalog
from viska.core.models.downloader import DONE, FAILED, DownloadManager
from viska.core.models.registry import is_installed, models_dir
from viska.core.settings import SettingsService
from viska.core.sysinfo import system_ram_gb


def verified_gpu_kind() -> str:
    """"cuda" only when the CTranslate2 CUDA runtime is verified, else "none".

    A visible ``nvidia-smi`` is not enough: without Viska's optional CUDA
    runtime a CT2 model cannot run, and the first dictation would fail.
    GGML models work on the CPU everywhere, so they are the safe default.
    """
    try:
        from viska.core.gpu import detect_acceleration

        status = detect_acceleration()
    except Exception:
        return "none"
    return "cuda" if status.profile == "nvidia-cuda" and status.active else "none"


COHERE_2B_ID = "cohere-transcribe-2-q8_0"
COHERE_NANO_ID = "cohere-transcribe-2-nano-q8_0"


def recommended_cohere_id(ram_gb: float, platform: str, cpu_count: int) -> str:
    """The Cohere Transcribe 2 variant that suits this computer; "" if none is offered.

    The 2B model wants 16 GB and Apple Silicon or at least 8 cores; the Nano model
    fits everything else. "" when Cohere is not offered on ``platform`` at all.
    """
    offered = {m.id for m in load_catalog(platform=platform).models if m.engine == "cohere"}
    if COHERE_NANO_ID not in offered:
        return ""
    if ram_gb >= 16 and (platform == "darwin-arm64" or cpu_count >= 8) and COHERE_2B_ID in offered:
        return COHERE_2B_ID
    return COHERE_NANO_ID


def default_dictation_languages(ui_language: str) -> list[str]:
    """The dictation languages the introduction preselects for an interface language.

    Mirrors ``defaultDictationLanguages()`` in ui/Main.qml, which is what the user sees.
    """
    code = ui_language.replace("-", "_")
    if code in ("pt", "pt_BR"):
        return ["pt"]
    if code == "sv":
        return ["sv", "en"]
    if code in ("en", "de", "fr", "es"):
        return [code]
    return ["en"]


def _whisper_tier(ram_gb: float) -> str:
    if ram_gb < 4:
        return "whisper-tiny-ggml-q5"
    if ram_gb < 8:
        return "whisper-base-ggml-q5"
    if ram_gb < 16:
        return "whisper-small-ggml-q5"
    return "whisper-large-v3-turbo-ggml-q5"


def recommend_model(
    catalog: Catalog, ram_gb: float, languages: Sequence[str], gpu_kind: str = ""
) -> CatalogModel | None:
    """The first-run model for the chosen dictation languages, in this order:

    1. Swedish first (alone, or the main language before others): KB-Whisper, by
       RAM (and a verified CUDA runtime). Swedish quality matters most to someone
       who dictates mainly in Swedish; a model for the other languages can follow.
    2. Swedish after another language, or automatic detection: multilingual
       Whisper (the Swedish specialist can be picked later).
    3. No Swedish, no automatic detection, no Russian, every language one the
       Cohere model lists, RAM of at least 4 GB and Cohere offered here: Cohere.
    4. Anything else: multilingual Whisper.
    """
    chosen = [languages] if isinstance(languages, str) else list(languages)
    codes = set(chosen)
    if chosen and chosen[0] == "sv" and "auto" not in codes:
        if gpu_kind == "":
            gpu_kind = verified_gpu_kind()
        if gpu_kind == "cuda" and ram_gb >= 8:
            tier = "kb-whisper-small-ct2"  # GPU-ready format for NVIDIA
        elif ram_gb < 4:
            tier = "kb-whisper-tiny-ggml-q5"
        elif ram_gb < 8:
            tier = "kb-whisper-base-ggml-q5"
        else:
            tier = "kb-whisper-small-ggml-q5"  # the Swedish default
        return catalog.by_id(tier)
    if codes and not codes & {"sv", "auto", "ru"} and ram_gb >= 4:
        cohere = catalog.by_id(
            recommended_cohere_id(ram_gb, current_platform(), os.cpu_count() or 1)
        )
        if cohere is not None and all(cohere.supports_language(code) for code in codes):
            return cohere
    return catalog.by_id(_whisper_tier(ram_gb))


class OnboardingController(QObject):
    """Backs the first-run wizard in QML."""

    recommendationChanged = Signal()
    progressChanged = Signal()
    stateChanged = Signal(str)  # "", "downloading", "done", "failed", "canceled"

    def __init__(
        self,
        settings: SettingsService,
        downloads: DownloadManager | None = None,
        ui_language: str = "en",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._ui_language = ui_language
        self._catalog = load_catalog()
        self._ram_gb = system_ram_gb()
        self._dir = models_dir(settings.models_dir_value())
        self._downloads = downloads or DownloadManager(self._dir, parent=self)
        self._downloads.progressChanged.connect(self._on_progress)
        self._downloads.stateChanged.connect(self._on_state)
        self._downloads.downloadFailed.connect(self._on_failed)
        self._progress = 0.0
        self._state = ""
        self._error = ""
        # Until the user picks dictation languages: what the introduction preselects.
        self._recommended = recommend_model(
            self._catalog, self._ram_gb, default_dictation_languages(ui_language)
        )

    # -- wizard actions ----------------------------------------------------

    @Slot(str)
    def chooseLanguage(self, code: str) -> None:
        """Set the interface language.

        The model recommendation follows the dictation languages, not the
        menu language: the wizard may already be downloading the model.
        """
        self._settings.setProperty("language", code)
        # The menu language is also the most likely first dictation language.
        dictation = {"sv": "sv", "en": "en", "de": "de", "es": "es", "fr": "fr", "pt_BR": "pt"}
        if code in dictation:
            self._settings.setProperty("activeLanguage", dictation[code])

    @Slot("QVariantList")
    def chooseDictationLanguages(self, codes: list[str]) -> None:
        """The languages the user dictates in become the language rotation.

        The first choice becomes the active language; the whole set decides the
        recommended model (see ``recommend_model``).
        """
        chosen = [str(code) for code in codes if code]
        if not chosen:
            return
        for code in chosen:
            self._settings.setLanguageFavorite(code, True)
        for code in self._settings.language_favorites_value():
            if code not in chosen:
                self._settings.setLanguageFavorite(code, False)
        for index, code in enumerate(chosen):
            self._settings.moveLanguageFavorite(code, index)
        self._settings.setProperty("activeLanguage", chosen[0])
        self._retarget(recommend_model(self._catalog, self._ram_gb, chosen))

    def _retarget(self, model: CatalogModel | None) -> None:
        """Switch the recommendation; a download already begun follows it.

        The wizard starts the download on its first page, so a later
        language choice that needs another model cancels the stale
        download and fetches the right one instead.
        """
        old = self._recommended
        self._recommended = model
        self.recommendationChanged.emit()
        if (old.id if old else None) == (model.id if model else None):
            return
        started = self._state != ""
        if old is not None and self._state == "downloading":
            self._downloads.cancel(old.id)
        self._progress = 0.0
        self._error = ""
        self.progressChanged.emit()
        self._set_state("")
        if started:
            self.startDownload()

    @Slot()
    def startDownload(self) -> None:
        model = self._recommended
        if model is None or self._usable(model):
            self._set_state("done")
            return
        self._error = ""
        if self._downloads.enqueue(model):
            self._set_state("downloading")

    @Slot()
    def cancelDownload(self) -> None:
        if self._recommended is not None:
            self._downloads.cancel(self._recommended.id)

    @Slot()
    def finish(self) -> None:
        self._settings.setProperty("onboardingDone", True)

    # -- download plumbing ---------------------------------------------------

    def _on_progress(self, model_id: str, received: int, total: int) -> None:
        if self._recommended is None or model_id != self._recommended.id:
            return
        progress = received / total if total else 0.0
        # Throttle to whole-percent steps — per-chunk emits flooded the UI.
        if int(progress * 100) == int(self._progress * 100):
            return
        self._progress = progress
        self.progressChanged.emit()

    def _usable(self, model: CatalogModel) -> bool:
        from viska.core.runtimes import runtime_ready_for

        return is_installed(model, self._dir) and runtime_ready_for(model, self._dir)

    def _on_failed(self, model_id: str, error: str) -> None:
        # A failed runtime is reported here (not in stateChanged) while the model's own
        # weights may still finish: remember why, so "done" can become "failed".
        if self._recommended is not None and model_id == self._recommended.id:
            self._error = error

    def _on_state(self, model_id: str, state: str, detail: str) -> None:
        if self._recommended is None or model_id != self._recommended.id:
            return
        if state == DONE:
            self._progress = 1.0
            self.progressChanged.emit()
            if self._recommended is not None and not self._usable(self._recommended):
                # The weights arrived but the Cohere runtime did not: nothing is assigned,
                # and "Try again" fetches only the runtime.
                self._error = self._error or "the Cohere runtime could not be installed"
                self._set_state("failed")
                return
            if self._recommended is not None:
                from viska.core.models.controller import auto_assign_language

                auto_assign_language(self._settings, self._recommended)
            self._set_state("done")
        elif state == FAILED:
            self._error = detail
            self._set_state("failed")
        elif state == "canceled":
            self._set_state("canceled")

    def _set_state(self, state: str) -> None:
        self._state = state
        self.stateChanged.emit(state)

    # -- QML-facing properties ------------------------------------------------

    def _get_model_name(self) -> str:
        return self._recommended.name if self._recommended else ""

    def _get_model_size_mb(self) -> int:
        return round(self._recommended.size_bytes / 1e6) if self._recommended else 0

    def _get_ram_gb(self) -> float:
        return round(self._ram_gb, 1)

    def _get_progress(self) -> float:
        return self._progress

    def _get_state(self) -> str:
        return self._state

    def _get_error(self) -> str:
        return self._error

    def _get_installed(self) -> bool:
        return self._recommended is not None and self._usable(self._recommended)

    recommendedModelName = Property(str, _get_model_name, notify=recommendationChanged)
    recommendedSizeMb = Property(int, _get_model_size_mb, notify=recommendationChanged)
    ramGb = Property(float, _get_ram_gb, constant=True)
    progress = Property(float, _get_progress, notify=progressChanged)
    downloadState = Property(str, _get_state, notify=stateChanged)
    errorDetail = Property(str, _get_error, notify=stateChanged)
    modelInstalled = Property(bool, _get_installed, notify=stateChanged)
