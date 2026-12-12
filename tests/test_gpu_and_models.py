"""GPU detection, accelerator profiles, engine device plumbing and model UI."""

import sys
import threading
import types
from http.server import ThreadingHTTPServer

import pytest
from test_downloader import CONTENT, RangeHandler, make_model

import viska.core.gpu as gpu_mod
from viska.core.cuda_runtime import CudaRuntimeStatus
from viska.core.gpu import AcceleratorStatus, detect_gpu
from viska.core.models.catalog import CatalogModel, ModelLicense, load_catalog
from viska.core.models.controller import ModelsController, auto_assign_language
from viska.core.models.downloader import DownloadManager
from viska.core.models.registry import is_installed, model_path
from viska.core.onboarding import recommend_model
from viska.core.settings import SettingsService


class TestGpuDetection:
    def _vulkan_device(self, monkeypatch, summary: str):
        monkeypatch.setattr(gpu_mod.shutil, "which", lambda name: "/usr/bin/vulkaninfo")
        monkeypatch.setattr(gpu_mod, "_run_ok", lambda cmd: (True, summary))
        return gpu_mod._vulkan_device()

    def test_never_raises_and_caches(self) -> None:
        detect_gpu.cache_clear()
        status = detect_gpu()
        assert status.kind in ("cuda", "vulkan", "none")
        assert detect_gpu() is status  # cached

    def test_no_tools_means_none_with_hint(self, monkeypatch) -> None:
        gpu_mod.detect_acceleration.cache_clear()
        monkeypatch.setattr(gpu_mod.platform, "system", lambda: "Linux")
        monkeypatch.setattr(gpu_mod.shutil, "which", lambda _: None)
        status = gpu_mod._detect()
        assert status.kind == "none"
        assert "cuda" in status.fix_hint.lower() or "NVIDIA" in status.fix_hint

    def test_vulkan_summary_detects_integrated_amd_apu(self, monkeypatch) -> None:
        result = self._vulkan_device(
            monkeypatch,
            """GPU0:
    deviceName = AMD Radeon 780M
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    driverVersion = 24.0.3
    driverInfo = Mesa 24.0.3
""",
        )
        assert result == (True, "AMD Radeon 780M", "Mesa 24.0.3 (24.0.3)", True)

    def test_vulkan_summary_detects_discrete_device_without_name_heuristics(
        self, monkeypatch
    ) -> None:
        result = self._vulkan_device(
            monkeypatch,
            """GPU0:
    deviceName = Generic graphics adapter
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    driverVersion = 550.90
    driverInfo = NVIDIA 550.90
""",
        )
        assert result == (True, "Generic graphics adapter", "NVIDIA 550.90 (550.90)", False)

    def test_vulkan_summary_rejects_cpu_only_before_backend_probe(self, monkeypatch) -> None:
        summary = """GPU0:
    deviceName = llvmpipe (LLVM 18.1.0, 256 bits)
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    driverVersion = 1
    driverInfo = Mesa llvmpipe
"""
        assert self._vulkan_device(monkeypatch, summary) == (False, "", "", False)
        monkeypatch.setattr(gpu_mod.platform, "system", lambda: "Linux")
        monkeypatch.setattr(gpu_mod, "_nvidia_status", lambda: None)

        def backend_probe() -> bool:
            raise AssertionError("CPU-only Vulkan must not probe the backend")

        monkeypatch.setattr(gpu_mod, "whispercpp_vulkan_backend_available", backend_probe)
        status = gpu_mod._detect_acceleration()
        assert status.profile == "cpu"
        assert not status.active

    @pytest.mark.parametrize(
        "summary",
        (
            "",
            "GPU0:\n    deviceName = AMD Radeon 780M\n",
            "GPU0:\n    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU\n",
            "not a Vulkan summary",
        ),
    )
    def test_vulkan_summary_rejects_empty_or_malformed_blocks(self, monkeypatch, summary) -> None:
        assert self._vulkan_device(monkeypatch, summary) == (False, "", "", False)

    def test_vulkan_summary_skips_cpu_block_for_first_real_gpu(self, monkeypatch) -> None:
        result = self._vulkan_device(
            monkeypatch,
            """GPU0:
    deviceName = lavapipe (LLVM 18.1.0, 256 bits)
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
GPU1:
    deviceName = AMD Radeon RX 7800 XT
    deviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU
    driverVersion = 24.1.0
    driverInfo = Mesa 24.1.0
""",
        )
        assert result == (True, "AMD Radeon RX 7800 XT", "Mesa 24.1.0 (24.1.0)", False)

    def test_apple_metal_requires_the_native_backend(self, monkeypatch) -> None:
        gpu_mod.detect_acceleration.cache_clear()
        monkeypatch.setattr(gpu_mod.platform, "system", lambda: "Darwin")
        monkeypatch.setattr(gpu_mod.platform, "machine", lambda: "arm64")
        monkeypatch.setattr(gpu_mod, "whispercpp_metal_backend_available", lambda: True)
        status = gpu_mod.detect_acceleration()
        assert status.profile == "apple-metal"
        assert status.active
        assert gpu_mod.resolve_ggml_accelerator("auto")[0] == "apple-metal"

    def test_frozen_macos_frameworks_are_scanned_for_metal(self, monkeypatch, tmp_path) -> None:
        framework = tmp_path / "Frameworks"
        framework.mkdir()
        (framework / "libggml-metal.0.dylib").write_bytes(b"test")
        monkeypatch.setattr(gpu_mod.importlib.util, "find_spec", lambda _name: None)
        monkeypatch.setattr(gpu_mod.sys, "_MEIPASS", str(tmp_path), raising=False)
        assert gpu_mod.whispercpp_metal_backend_available()

    def test_vulkan_hardware_without_viska_backend_stays_cpu(self, monkeypatch) -> None:
        gpu_mod.detect_acceleration.cache_clear()
        monkeypatch.setattr(gpu_mod.platform, "system", lambda: "Linux")
        monkeypatch.setattr(gpu_mod, "_nvidia_status", lambda: None)
        monkeypatch.setattr(
            gpu_mod, "_vulkan_device", lambda: (True, "AMD Radeon 780M", "24.0", True)
        )
        monkeypatch.setattr(gpu_mod, "whispercpp_vulkan_backend_available", lambda: False)
        status = gpu_mod.detect_acceleration()
        assert status.profile == "vulkan"
        assert status.state == "detected"
        assert gpu_mod.resolve_ggml_accelerator("auto")[0] == "cpu"

    def test_verified_vulkan_selects_ggml_acceleration(self, monkeypatch) -> None:
        gpu_mod.detect_acceleration.cache_clear()
        monkeypatch.setattr(gpu_mod.platform, "system", lambda: "Linux")
        monkeypatch.setattr(gpu_mod, "_nvidia_status", lambda: None)
        monkeypatch.setattr(
            gpu_mod, "_vulkan_device", lambda: (True, "AMD Radeon 780M", "24.0", True)
        )
        monkeypatch.setattr(gpu_mod, "whispercpp_vulkan_backend_available", lambda: True)
        status = gpu_mod.detect_acceleration()
        assert status.profile == "vulkan"
        assert status.active and status.integrated
        assert gpu_mod.resolve_ggml_accelerator("vulkan")[0] == "vulkan"

    def test_nvidia_smi_detected(self, monkeypatch) -> None:
        monkeypatch.setattr(
            gpu_mod.shutil,
            "which",
            lambda name: "/usr/bin/nvidia-smi" if name == "nvidia-smi" else None,
        )
        monkeypatch.setattr(gpu_mod, "_run_ok", lambda cmd: (True, "GeForce RTX 4070"))
        status = gpu_mod._detect()
        assert status.kind == "cuda"
        assert "4070" in status.detail


class TestEngineDevice:
    def test_auto_resolves_cpu_without_gpu(self, monkeypatch, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        monkeypatch.setattr(
            "viska.core.cuda_runtime.probe_cuda_runtime",
            lambda: type("Runtime", (), {"cuda_ready": False, "supported_compute_types": ()})(),
        )
        engine = FasterWhisperEngine(tmp_path, device="auto")
        assert engine._resolve_device() == ("cpu", "auto")

    def test_auto_resolves_cuda_with_gpu(self, monkeypatch, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        monkeypatch.setattr(
            "viska.core.cuda_runtime.probe_cuda_runtime",
            lambda: type(
                "Runtime", (), {"cuda_ready": True, "supported_compute_types": ("int8_float16",)}
            )(),
        )
        engine = FasterWhisperEngine(tmp_path, device="auto")
        assert engine._resolve_device() == ("cuda", "int8_float16")

    def test_auto_falls_back_to_cpu_when_ct2_cuda_probe_fails(self, monkeypatch, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        monkeypatch.setattr(
            "viska.core.cuda_runtime.probe_cuda_runtime",
            lambda: type("Runtime", (), {"cuda_ready": False, "supported_compute_types": ()})(),
        )
        engine = FasterWhisperEngine(tmp_path, device="auto")
        assert engine._resolve_device() == ("cpu", "auto")

    def test_auto_uses_float16_when_blackwell_disables_int8(self, monkeypatch, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        monkeypatch.setattr(
            "viska.core.cuda_runtime.probe_cuda_runtime",
            lambda: type(
                "Runtime", (), {"cuda_ready": True, "supported_compute_types": ("float16",)}
            )(),
        )
        engine = FasterWhisperEngine(tmp_path, device="auto")
        assert engine._resolve_device() == ("cuda", "float16")

    def test_explicit_cpu_wins(self, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        engine = FasterWhisperEngine(tmp_path, device="cpu")
        assert engine._resolve_device() == ("cpu", "auto")

    def test_ct2_metal_or_vulkan_request_is_cpu_not_a_false_gpu_claim(self, tmp_path) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.fasterwhisper import FasterWhisperEngine

        engine = FasterWhisperEngine(tmp_path, device="vulkan")
        assert engine._resolve_device() == ("cpu", "auto")
        assert "CT2" in engine.accelerator_fallback

    def test_whispercpp_uses_context_params_and_falls_back_once(
        self, monkeypatch, tmp_path
    ) -> None:
        pytest.importorskip("numpy")
        from viska.core.engines.whispercpp import WhisperCppEngine

        model_path = tmp_path / "model.bin"
        model_path.write_bytes(b"model")
        calls: list[dict[str, object]] = []

        class FakeModel:
            def __init__(self, _path, **kwargs):
                calls.append(kwargs)
                if kwargs["context_params"]["use_gpu"]:
                    raise RuntimeError("Vulkan device lost")

        fake_package = types.ModuleType("pywhispercpp")
        fake_model_module = types.ModuleType("pywhispercpp.model")
        fake_model_module.Model = FakeModel
        monkeypatch.setitem(sys.modules, "pywhispercpp", fake_package)
        monkeypatch.setitem(sys.modules, "pywhispercpp.model", fake_model_module)
        monkeypatch.setattr(
            gpu_mod,
            "resolve_ggml_accelerator",
            lambda _request: ("vulkan", AcceleratorStatus("vulkan", "active", "AMD Radeon")),
        )

        engine = WhisperCppEngine(model_path, device="vulkan")
        engine.load()
        assert [call["context_params"] for call in calls] == [
            {"use_gpu": True, "gpu_device": 0},
            {"use_gpu": False, "gpu_device": 0},
        ]
        assert engine.active_accelerator == "cpu"
        assert "device lost" in engine.accelerator_fallback


class TestRecommendationDeviceAware:
    def test_cuda_swedish_gets_ct2(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        model = recommend_model(catalog, 16, ["sv"], gpu_kind="cuda")
        assert model is not None and model.id == "kb-whisper-small-ct2"

    def test_cpu_swedish_gets_ggml(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        model = recommend_model(catalog, 16, ["sv"], gpu_kind="none")
        assert model is not None and model.id == "kb-whisper-small-ggml-q5"


class TestCatalogCuration:
    def test_english_specialist_models_exist(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        for mid in (
            "whisper-tiny-en-ggml-q5",
            "whisper-base-en-ggml-q5",
            "whisper-small-en-ggml-q5",
        ):
            model = catalog.by_id(mid)
            assert model is not None and model.languages == ("en",)

    def test_every_model_has_both_blurbs(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        for model in catalog.models:
            assert model.blurb_for("en"), model.id
            assert model.blurb_for("sv"), model.id

    def test_large_ct2_models_exist_for_swedish_and_multilingual(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        expected = {
            "kb-whisper-medium-ct2": ("sv",),
            "kb-whisper-large-ct2": ("sv",),
            "whisper-large-v3-ct2": ("multi",),
            "whisper-large-v3-turbo-ct2": ("multi",),
        }
        for model_id, languages in expected.items():
            model = catalog.by_id(model_id)
            assert model is not None
            assert model.engine == "fasterwhisper"
            assert model.format == "ct2-fp16"
            assert model.languages == languages
            assert model.files
            assert sum(item.size_bytes for item in model.files) == model.size_bytes

    def test_multilingual_large_v3_q5_is_pinned_for_ggml(self, tmp_path) -> None:
        model = load_catalog(user_path=tmp_path / "none.json").by_id("whisper-large-v3-ggml-q5")
        assert model is not None
        assert model.engine == "whispercpp" and model.languages == ("multi",)
        assert "/resolve/" in model.url and len(model.sha256) == 64

    def test_blurb_falls_back_to_english(self, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        model = catalog.models[0]
        assert model.blurb_for("de") == model.blurb_for("en")


@pytest.fixture
def models_env(qapp, tmp_path, monkeypatch):
    RangeHandler.content = CONTENT
    RangeHandler.honor_range = True
    RangeHandler.slow = False
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}/model.bin"
    fake = make_model(url, model_id="ui-model")

    import viska.core.models.controller as controller_mod

    class FakeCatalog:
        models = (fake,)

        def by_id(self, mid):
            return fake if mid == "ui-model" else None

    monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
    settings = SettingsService(tmp_path / "config.json")
    settings.setProperty("models_dir", "")  # default; dir comes from manager below
    monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
    manager = DownloadManager(tmp_path)
    controller = ModelsController(settings, manager)
    yield controller, settings, fake, tmp_path
    manager.shutdown()
    httpd.shutdown()


class TestModelsController:
    def test_progress_does_not_emit_rows_changed(self, models_env) -> None:
        controller, *_ = models_env
        row_events: list[bool] = []
        progress_events: list[str] = []
        controller.rowsChanged.connect(lambda: row_events.append(True))
        controller.progressChanged.connect(progress_events.append)
        controller._on_progress("ui-model", 1_000_000, 2_000_000)
        assert row_events == []
        assert progress_events == ["ui-model"]

    def test_download_updates_rows_and_automaps(self, models_env, qtbot) -> None:
        controller, settings, fake, tmp_path = models_env
        rows = controller._get_rows()
        assert rows[0]["installed"] is False
        with qtbot.waitSignal(
            controller.rowsChanged,
            timeout=15000,
            check_params_cb=lambda *a: controller._get_rows()[0]["installed"],
        ):
            controller.download("ui-model")
        assert is_installed(fake, tmp_path)
        # sv model auto-assigned to the empty sv slot (downloadFinished is
        # delivered after the state-driven rowsChanged → wait for it)
        qtbot.waitUntil(lambda: settings.language_model_for("sv") == "ui-model", timeout=5000)

    def test_preparing_state_keeps_model_row_downloading(self, models_env) -> None:
        controller, *_ = models_env
        controller._on_state("ui-model", "preparing", "")
        assert controller._get_rows()[0]["downloading"] is True

    def test_remove_uninstalls(self, models_env, qtbot) -> None:
        controller, settings, fake, tmp_path = models_env
        model_path(fake, tmp_path).write_bytes(CONTENT)
        assert controller._get_rows()[0]["installed"]
        controller.remove("ui-model")
        assert not controller._get_rows()[0]["installed"]

    def test_gpu_summary_present(self, models_env) -> None:
        controller, *_ = models_env
        assert controller.gpuKind in ("cuda", "vulkan", "none")
        assert controller.gpuSummary

    def test_rows_identify_ct2_gpu_models(self, qapp, tmp_path, monkeypatch) -> None:
        import viska.core.models.controller as controller_mod

        monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        try:
            rows = {row["id"]: row for row in controller._get_rows()}
            assert rows["kb-whisper-medium-ct2"]["ct2"] is True
            assert rows["kb-whisper-medium-ggml-q5"]["ct2"] is False
        finally:
            manager.shutdown()

    def test_cpu_choice_never_marks_a_compatible_gpu_model_green(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        import viska.core.models.controller as controller_mod

        monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        settings.sttDevice = "cpu"
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        try:
            controller._accelerator_status = AcceleratorStatus(
                "apple-metal", "active", "Apple Silicon", backend_available=True
            )
            rows = {row["id"]: row for row in controller._get_rows()}
            row = rows["kb-whisper-medium-ggml-q5"]
            assert row["acceleratorLabel"] == "Apple Metal · GGML"
            assert row["gpuActive"] is False
            assert row["gpu"] is False
        finally:
            manager.shutdown()

    def test_verified_cuda_status_is_exposed_to_qml(self, models_env) -> None:
        controller, *_ = models_env
        controller._cuda_status = CudaRuntimeStatus(
            system="Linux",
            architecture="x86_64",
            nvidia_smi_found=True,
            gpu_names=("GeForce RTX 5090",),
            driver_version="590.1",
            faster_whisper_installed=True,
            ctranslate2_installed=True,
            cuda_device_count=1,
            supported_compute_types=("float16",),
            state="ready",
            action="ready",
        )

        assert controller.nvidiaReady is True
        assert controller.gpuKind == "cuda"
        assert "RTX 5090" in controller.gpuSummary
        assert controller.nvidiaSetupCommand == "sudo viska-gpu-setup install"

    def test_nemotron_row_warns_when_runtime_missing(self, qapp, tmp_path, monkeypatch) -> None:
        import viska.core.models.controller as controller_mod

        nemotron = CatalogModel(
            id="nemotron-ui",
            name="Nemotron UI",
            engine="nemotron",
            format="sherpa-onnx-int8",
            languages=("multi",),
            tier="medium",
            recommended=False,
            url="https://example.org/nemotron.tar.bz2",
            sha256="0" * 64,
            size_bytes=1,
            license=ModelLicense("openmdw-1.1", ""),
            unpack=True,
        )

        class FakeCatalog:
            models = (nemotron,)

            def by_id(self, mid):
                return nemotron if mid == "nemotron-ui" else None

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        monkeypatch.setattr(controller_mod, "find_spec", lambda name: None)
        monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        try:
            row = controller._get_rows()[0]
            assert "sherpa-onnx" in row["dependencyHint"]
            controller.download("nemotron-ui")
            assert not controller._get_rows()[0]["downloading"]
        finally:
            manager.shutdown()

    def test_external_nvidia_row_uses_setup_hint(self, qapp, tmp_path, monkeypatch) -> None:
        import viska.core.models.controller as controller_mod

        parakeet = CatalogModel(
            id="nvidia-parakeet-test",
            name="NVIDIA Parakeet Test",
            engine="parakeet",
            format="external-transformers",
            languages=("multi",),
            tier="medium",
            recommended=False,
            url="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3",
            sha256="",
            size_bytes=1200000000,
            license=ModelLicense("CC-BY-4.0", ""),
            downloadable=False,
            runtime="parakeet",
            model_ref="nvidia/parakeet-tdt-0.6b-v3",
        )

        class FakeCatalog:
            models = (parakeet,)

            def by_id(self, mid):
                return parakeet if mid == "nvidia-parakeet-test" else None

        monkeypatch.setattr(controller_mod, "load_catalog", lambda: FakeCatalog())
        monkeypatch.setattr(controller_mod, "models_dir", lambda override="": tmp_path)
        monkeypatch.setattr(controller_mod, "is_installed", lambda model, directory: False)
        settings = SettingsService(tmp_path / "config.json")
        manager = DownloadManager(tmp_path)
        controller = ModelsController(settings, manager)
        try:
            row = controller._get_rows()[0]
            assert row["external"] is True
            assert row["downloadable"] is False
            assert "python3.11 -m venv" in row["dependencyHint"]
            controller.download("nvidia-parakeet-test")
            assert not controller._get_rows()[0]["downloading"]
        finally:
            manager.shutdown()


class TestAutoAssign:
    def test_multilingual_fills_both_empty_slots(self, qapp, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        settings = SettingsService(tmp_path / "config.json")
        multi = catalog.by_id("whisper-small-ggml-q5")
        auto_assign_language(settings, multi)
        assert settings.language_model_for("sv") == "whisper-small-ggml-q5"
        assert settings.language_model_for("en") == "whisper-small-ggml-q5"

    def test_existing_mapping_untouched(self, qapp, tmp_path) -> None:
        catalog = load_catalog(user_path=tmp_path / "none.json")
        settings = SettingsService(tmp_path / "config.json")
        settings.set_language_model("sv", "kb-whisper-small-ggml-q5")
        auto_assign_language(settings, catalog.by_id("kb-whisper-tiny-ggml-q5"))
        assert settings.language_model_for("sv") == "kb-whisper-small-ggml-q5"
