"""S5-9: Nemotron-3.5-ASR engine + tar.bz2 download + 3-way language rotation.

Unit tests for the streaming Nemotron engine (sherpa-onnx), the tar.bz2
unpack path in the download manager, and the sv→en→ml language rotation
in the tray and dictation service.
"""

from __future__ import annotations

import builtins
import sys
import tarfile
import types

import pytest

np = pytest.importorskip("numpy")

from viska.core.models.catalog import CatalogModel, ModelLicense  # noqa: E402
from viska.core.settings import SettingsService  # noqa: E402
from viska.core.state import AppController, AppState  # noqa: E402
from viska.tray import LANGUAGE_NAMES, TrayIcon, make_tray_icon  # noqa: E402

NEMOTRON_MODEL = CatalogModel(
    id="nemotron-test",
    name="Nemotron test",
    engine="nemotron",
    format="sherpa-onnx-int8",
    languages=("multi",),
    tier="medium",
    recommended=False,
    url="https://example.org/nemotron.tar.bz2",
    sha256="0" * 64,
    size_bytes=473_894_907,
    license=ModelLicense("openmdw-1.1", ""),
    unpack=True,
)


class TestNemotronEngineLifecycle:
    """The engine must never crash on missing deps/model — surface a hint."""

    def test_missing_extra_raises_with_install_hint(self, tmp_path, monkeypatch) -> None:
        from viska.core.engines.nemotron import NemotronAsrEngine

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "sherpa_onnx":
                raise ImportError("No module named 'sherpa_onnx'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        engine = NemotronAsrEngine(tmp_path)
        with pytest.raises(RuntimeError) as exc:
            engine.load()
        assert "sherpa-onnx" in str(exc.value).lower()
        assert "nemotron" in exc.value.hint.lower()

    def test_load_builds_recognizer_when_files_exist(self, tmp_path, monkeypatch) -> None:
        from viska.core.engines.nemotron import NemotronAsrEngine

        for name in ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"):
            (tmp_path / name).write_bytes(b"x")

        calls: list[dict[str, object]] = []

        class FakeRecognizer:
            @staticmethod
            def from_transducer(**kwargs):
                calls.append(kwargs)
                return object()

        fake_module = types.SimpleNamespace(OnlineRecognizer=FakeRecognizer)
        monkeypatch.setitem(sys.modules, "sherpa_onnx", fake_module)

        engine = NemotronAsrEngine(tmp_path, threads=2)
        engine.load()

        assert engine.is_loaded
        assert calls and calls[0]["model_type"] == "nemotron"
        assert calls[0]["num_threads"] == 2

    def test_transcribe_before_load_raises(self, tmp_path) -> None:
        from viska.core.engines.nemotron import NemotronAsrEngine

        engine = NemotronAsrEngine(tmp_path)
        with pytest.raises(RuntimeError, match="call load"):
            engine.transcribe(np.zeros(16000, dtype=np.float32))

    def test_unload_when_not_loaded_is_safe(self, tmp_path) -> None:
        from viska.core.engines.nemotron import NemotronAsrEngine

        engine = NemotronAsrEngine(tmp_path)
        engine.unload()  # must not raise

    def test_missing_model_files_raise_with_redownload_hint(self, tmp_path) -> None:
        # The engine directory exists but the ONNX files are missing — the
        # user needs to re-download the model, not install an extra.
        pytest.importorskip("sherpa_onnx")
        from viska.core.engines.nemotron import NemotronAsrEngine

        model_dir = tmp_path / "nemotron-test"
        model_dir.mkdir()
        engine = NemotronAsrEngine(model_dir)
        with pytest.raises(RuntimeError) as exc:
            engine.load()
        assert "missing" in str(exc.value).lower()
        assert "re-download" in exc.value.hint.lower()


class TestNemotronTranscriptionLanguage:
    """The 'ml' active language maps to 'auto' for auto-detect."""

    def test_ml_language_returns_auto(self, qapp, tmp_path) -> None:
        from viska.core.dictation import DictationService

        settings = SettingsService(tmp_path / "config.json")
        settings.activeLanguage = "ml"
        controller = AppController()
        svc = DictationService(controller, settings)
        assert svc.transcription_language() == "auto"
        svc.shutdown()

    def test_sv_language_passes_through(self, qapp, tmp_path) -> None:
        from viska.core.dictation import DictationService

        settings = SettingsService(tmp_path / "config.json")
        settings.activeLanguage = "sv"
        controller = AppController()
        svc = DictationService(controller, settings)
        assert svc.transcription_language() == "sv"
        svc.shutdown()

    def test_explicit_hint_overrides_ml(self, qapp, tmp_path) -> None:
        from viska.core.dictation import DictationService

        settings = SettingsService(tmp_path / "config.json")
        settings.activeLanguage = "ml"
        settings.languageHint = "en-US"
        controller = AppController()
        svc = DictationService(controller, settings)
        assert svc.transcription_language() == "en-US"
        svc.shutdown()


class TestTarBz2Extraction:
    """The download manager must unpack tar.bz2 model packages into a directory."""

    def test_extract_tar_bz2_strips_top_dir(self, tmp_path) -> None:
        from viska.core.models.downloader import _extract_tar_bz2

        # Build a tar.bz2 with a top-level folder and two files inside.
        archive = tmp_path / "pkg.tar.bz2"
        top = "sherpa-onnx-nemotron-3.5-2026-06-11"
        with tarfile.open(archive, "w:bz2") as tar:
            # tarfile needs real files to add.
            f1 = tmp_path / "encoder.int8.onnx"
            f2 = tmp_path / "tokens.txt"
            f1.write_bytes(b"encoder payload")
            f2.write_bytes(b"tokens")
            tar.add(f1, arcname=f"{top}/encoder.int8.onnx")
            tar.add(f2, arcname=f"{top}/tokens.txt")

        dest = tmp_path / "nemotron-test"
        _extract_tar_bz2(archive, dest)
        # The top-level folder must be stripped — files land in dest root.
        assert (dest / "encoder.int8.onnx").read_bytes() == b"encoder payload"
        assert (dest / "tokens.txt").read_bytes() == b"tokens"
        assert not (dest / top).exists()

    def test_record_install_writes_file_count_sidecar(self, tmp_path) -> None:
        from viska.core.models.registry import is_installed, record_install

        model_dir = tmp_path / "nemotron-test"
        model_dir.mkdir()
        (model_dir / "encoder.int8.onnx").write_bytes(b"x")
        (model_dir / "tokens.txt").write_bytes(b"y")
        record_install(NEMOTRON_MODEL, tmp_path)
        assert is_installed(NEMOTRON_MODEL, tmp_path)

    def test_is_installed_false_when_dir_missing(self, tmp_path) -> None:
        from viska.core.models.registry import is_installed

        assert not is_installed(NEMOTRON_MODEL, tmp_path)

    def test_is_installed_false_when_sidecar_missing(self, tmp_path) -> None:
        from viska.core.models.registry import is_installed

        model_dir = tmp_path / "nemotron-test"
        model_dir.mkdir()
        (model_dir / "encoder.int8.onnx").write_bytes(b"x")
        # No sidecar → not installed.
        assert not is_installed(NEMOTRON_MODEL, tmp_path)


class TestCatalogNemotronEntry:
    """The bundled Nemotron entry must pass the pinned-catalog checks."""

    def test_nemotron_in_bundled_catalog(self, tmp_path) -> None:
        from viska.core.models.catalog import load_catalog

        catalog = load_catalog(user_path=tmp_path / "none.json")
        nemotron = catalog.by_id("nemotron-3.5-asr-streaming-0.6b")
        assert nemotron is not None
        assert nemotron.engine == "nemotron"
        assert nemotron.unpack is True
        assert "multi" in nemotron.languages
        assert nemotron.supports_language("sv")
        assert nemotron.supports_language("en")
        assert nemotron.supports_language("ml")
        assert nemotron.license.id == "openmdw-1.1"
        assert nemotron.url.endswith(".tar.bz2")

    def test_nemotron_path_is_a_directory(self, tmp_path) -> None:
        from viska.core.models.registry import model_path

        path = model_path(NEMOTRON_MODEL, tmp_path)
        assert path == tmp_path / "nemotron-test"
        # A directory path, not a .bin file — the engine looks for files inside.
        assert path.suffix == ""


class TestThreeWayLanguageRotation:
    """The tray rotates sv→en→ml based on which models are assigned."""

    def test_all_three_languages_have_names(self) -> None:
        assert set(LANGUAGE_NAMES) >= {"sv", "en", "ml"}
        assert LANGUAGE_NAMES["ml"] == "Multilingual"

    def test_icon_renders_ml_badge(self, qapp) -> None:
        assert not make_tray_icon(AppState.IDLE, "ML").isNull()

    def test_rotation_sv_to_en_to_ml(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("sv", "kb-whisper-small")
        settings.set_language_model("en", "whisper-small-en")
        settings.set_language_model("ml", "nemotron-3.5-asr-streaming-0.6b")
        tray = TrayIcon(AppController(), settings=settings)

        assert settings.activeLanguage == "sv"
        # sv → en
        tray._toggle_language()
        assert settings.activeLanguage == "en"
        # en → ml
        tray._toggle_language()
        assert settings.activeLanguage == "ml"
        # ml → sv (wraps around)
        tray._toggle_language()
        assert settings.activeLanguage == "sv"

    def test_rotation_skips_unassigned_language(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        # Only sv is assigned — en and ml are not. With just one language
        # available, the rotation is a no-op (nothing to switch to).
        settings.set_language_model("sv", "kb-whisper-small")
        tray = TrayIcon(AppController(), settings=settings)

        assert settings.activeLanguage == "sv"
        tray._toggle_language()
        # Only sv is available → stays sv.
        assert settings.activeLanguage == "sv"

    def test_rotation_with_two_languages(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("sv", "kb-whisper-small")
        settings.set_language_model("en", "whisper-small-en")
        tray = TrayIcon(AppController(), settings=settings)

        # sv ↔ en (only two assigned, no ml).
        assert settings.activeLanguage == "sv"
        tray._toggle_language()
        assert settings.activeLanguage == "en"
        tray._toggle_language()
        assert settings.activeLanguage == "sv"

    def test_menu_switch_text_shows_next_language(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("sv", "kb-whisper-small")
        settings.set_language_model("en", "whisper-small-en")
        settings.set_language_model("ml", "nemotron-3.5-asr-streaming-0.6b")
        tray = TrayIcon(AppController(), settings=settings)

        # Active is sv → next is en → menu shows "switch to English".
        tray._sync()
        actions = [a.text() for a in tray.contextMenu().actions() if not a.isSeparator()]
        assert any("Svenska" in t and "English" in t for t in actions)

        # Switch to en → next is ml → menu shows "switch to Multilingual".
        tray._toggle_language()
        tray._sync()
        actions = [a.text() for a in tray.contextMenu().actions() if not a.isSeparator()]
        assert any("English" in t and "Multilingual" in t for t in actions)

    def test_tooltip_shows_multilingual_for_ml(self, qapp, tmp_path) -> None:
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("ml", "nemotron-3.5-asr-streaming-0.6b")
        settings.activeLanguage = "ml"
        tray = TrayIcon(AppController(), settings=settings)
        tray._sync()
        assert "Multilingual" in tray.toolTip()


class TestAutoAssignMlLanguage:
    """Downloading a multilingual model auto-assigns it to the ml slot."""

    def test_auto_assign_fills_ml_slot(self, qapp, tmp_path) -> None:
        from viska.core.models.controller import auto_assign_language

        settings = SettingsService(tmp_path / "config.json")
        # No slots assigned yet.
        assert settings.language_model_for("ml") == ""
        auto_assign_language(settings, NEMOTRON_MODEL)
        assert settings.language_model_for("ml") == "nemotron-test"

    def test_auto_assign_does_not_overwrite_existing(self, qapp, tmp_path) -> None:
        from viska.core.models.controller import auto_assign_language

        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("ml", "already-there")
        auto_assign_language(settings, NEMOTRON_MODEL)
        assert settings.language_model_for("ml") == "already-there"
