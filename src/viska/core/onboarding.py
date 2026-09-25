"""Onboarding: recommend a model from RAM + language, download it, finish.

Swedish UI → kb-whisper (small as the default per the roadmap); other
languages → multilingual Whisper. RAM decides the tier so weak machines
get something that actually runs.
"""

from __future__ import annotations

from PySide6.QtCore import Property, QObject, Signal, Slot

from viska.core.models.catalog import Catalog, CatalogModel, load_catalog
from viska.core.models.downloader import DONE, FAILED, DownloadManager
from viska.core.models.registry import is_installed, models_dir
from viska.core.settings import SettingsService
from viska.core.sysinfo import system_ram_gb


def recommend_model(
    catalog: Catalog, ram_gb: float, ui_language: str, gpu_kind: str = ""
) -> CatalogModel | None:
    if gpu_kind == "":
        from viska.core.gpu import detect_gpu

        gpu_kind = detect_gpu().kind
    if ui_language == "sv":
        if gpu_kind == "cuda" and ram_gb >= 8:
            tier = "kb-whisper-small-ct2"  # GPU-ready format for NVIDIA
        elif ram_gb < 4:
            tier = "kb-whisper-tiny-ggml-q5"
        elif ram_gb < 8:
            tier = "kb-whisper-base-ggml-q5"
        else:
            tier = "kb-whisper-small-ggml-q5"  # the Swedish default
    else:
        if ram_gb < 4:
            tier = "whisper-tiny-ggml-q5"
        elif ram_gb < 8:
            tier = "whisper-base-ggml-q5"
        elif ram_gb < 16:
            tier = "whisper-small-ggml-q5"
        else:
            tier = "whisper-large-v3-turbo-ggml-q5"
    return catalog.by_id(tier)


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
        self._progress = 0.0
        self._state = ""
        self._error = ""
        self._recommended = recommend_model(self._catalog, self._ram_gb, ui_language)

    # -- wizard actions ----------------------------------------------------

    @Slot(str)
    def chooseLanguage(self, code: str) -> None:
        """UI language choice also re-targets the model recommendation."""
        self._settings.setProperty("language", code)
        if code in ("sv", "en"):
            self._settings.setProperty("activeLanguage", code)
        effective = code if code in ("sv", "en") else self._ui_language
        self._recommended = recommend_model(self._catalog, self._ram_gb, effective)
        self.recommendationChanged.emit()

    @Slot("QVariantList")
    def chooseDictationLanguages(self, codes: list[str]) -> None:
        """The languages the user dictates in become the language rotation.

        The first choice becomes the active language; Swedish in the set
        steers the recommendation to a KB-Whisper model, otherwise a
        multilingual model covers everything.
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
        effective = "sv" if "sv" in chosen else "en"
        self._recommended = recommend_model(self._catalog, self._ram_gb, effective)
        self.recommendationChanged.emit()

    @Slot()
    def startDownload(self) -> None:
        model = self._recommended
        if model is None or is_installed(model, self._dir):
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

    def _on_state(self, model_id: str, state: str, detail: str) -> None:
        if self._recommended is None or model_id != self._recommended.id:
            return
        if state == DONE:
            self._progress = 1.0
            self.progressChanged.emit()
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
        return self._recommended is not None and is_installed(self._recommended, self._dir)

    recommendedModelName = Property(str, _get_model_name, notify=recommendationChanged)
    recommendedSizeMb = Property(int, _get_model_size_mb, notify=recommendationChanged)
    ramGb = Property(float, _get_ram_gb, constant=True)
    progress = Property(float, _get_progress, notify=progressChanged)
    downloadState = Property(str, _get_state, notify=stateChanged)
    errorDetail = Property(str, _get_error, notify=stateChanged)
    modelInstalled = Property(bool, _get_installed, notify=stateChanged)
