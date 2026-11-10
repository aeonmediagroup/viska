"""Host mode B5: HostSetupController (models, Tailscale, service, proofreading summary)."""

from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QObject, Signal

from viska.core.models.catalog import load_catalog
from viska.core.settings import SettingsService
from viska.host.models import HostGpuInfo
from viska.host.service import ServiceResult, ServiceStatus
from viska.host.setup import HostSetupController, gpu_label
from viska.host.tailscale import CommandOutput, Tailscale

NAME = "my-pc.tail1234.ts.net"
GPU = HostGpuInfo("cuda", vram_mb=32607, name="NVIDIA GeForce RTX 5090")


class FakeModels(QObject):
    rowsChanged = Signal()
    progressChanged = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []
        self.downloads: list[str] = []

    def download(self, model_id: str) -> None:
        self.downloads.append(model_id)


class FakeHost:
    def __init__(self, running: bool = False) -> None:
        self.running = running
        self.log: list[str] = []

    def stop(self) -> None:
        self.running = False
        self.log.append("stop")

    def start(self) -> None:
        self.log.append("start")


class FakeService:
    def __init__(self) -> None:
        self.status = ServiceStatus(True)
        self.calls: list[str] = []
        self.result = ServiceResult(True, "ok")

    def restart_service(self):
        self.calls.append("restart")
        return self.result

    def install_service(self):
        self.calls.append("install")
        if self.result.ok:
            self.status = ServiceStatus(True, installed=True, enabled=True, active=True)
        return self.result

    def uninstall_service(self):
        self.calls.append("uninstall")
        if self.result.ok:
            self.status = ServiceStatus(True)
        return self.result

    def service_status(self):
        return self.status


def make(qapp, tmp_path, *, models=None, host=None, service=None, tailscale=None, **kw):
    settings = SettingsService(tmp_path / "config.json")
    settings._settings.models_dir = str(tmp_path / "models")
    controller = HostSetupController(
        settings,
        models=models,
        host=host,
        tailscale=tailscale,
        gpu_probe=lambda: kw.pop("gpu", GPU),
        service=service or FakeService(),
        service_probe=lambda port: {"status": "ok"},
        clipboard=lambda text: kw.setdefault("copied", []).append(text) or True,
        spawn=lambda work: work(),  # run "worker threads" inline
        platform=kw.get("platform", "linux"),
    )
    return settings, controller


def install(tmp_path, catalog_id: str) -> None:
    """Pretend a catalog model is installed by writing files of the pinned size."""
    model = load_catalog().by_id(catalog_id)
    directory = tmp_path / "models"
    directory.mkdir(exist_ok=True)
    if model.files:
        target = directory / model.id
        target.mkdir(exist_ok=True)
        for f in model.files:
            (target / f.name).write_bytes(b"")
            with open(target / f.name, "wb") as handle:
                handle.truncate(f.size_bytes)
    else:
        with open(directory / f"{model.id}.bin", "wb") as handle:
            handle.truncate(model.size_bytes)


class TestHardware:
    def test_label_shows_device_and_memory(self) -> None:
        assert gpu_label(GPU) == "NVIDIA GeForce RTX 5090 · 32 GB"
        assert gpu_label(HostGpuInfo("metal", ram_gb=16.0, name="Apple M2 Pro")) == (
            "Apple M2 Pro · 16 GB"
        )
        assert gpu_label(HostGpuInfo("cpu")) == ""

    def test_property_is_filled_by_the_first_refresh(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path)
        assert c.gpuLabel == ""
        c.refreshModels()
        assert c.gpuLabel == "NVIDIA GeForce RTX 5090 · 32 GB"

    def test_cpu_only_host_says_so(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, gpu=HostGpuInfo("cpu"))
        c.refreshModels()
        assert "CPU" in c.gpuLabel


class TestModelPicker:
    def test_rows_per_language_with_suggestion_preselected(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path)
        c.refreshModels()
        assert set(c.modelRows) == {"sv", "en"}
        assert c.modelChoices == {"sv": "kb-whisper-large-ct2",
                                  "en": "whisper-large-v3-turbo-ct2"}
        sv = c.modelRows["sv"]
        assert [r["id"] for r in sv if r["suggested"]] == ["kb-whisper-large-ct2"]
        engines = {r["text"].split(" · ")[1] for r in sv}
        assert engines == {"CT2", "ggml"}
        assert c.needsModelChoice is True

    def test_markers_show_installed_or_size(self, qapp, tmp_path) -> None:
        install(tmp_path, "kb-whisper-large-ct2")
        _, c = make(qapp, tmp_path)
        c.refreshModels()
        rows = {r["id"]: r for r in c.modelRows["sv"]}
        assert rows["kb-whisper-large-ct2"]["installed"] is True
        assert rows["kb-whisper-large-ct2"]["text"].endswith("installed")
        other = rows["kb-whisper-medium-ct2"]
        assert other["installed"] is False
        assert other["text"].endswith(("MB", "GB"))  # not installed: the download size

    def test_an_installed_model_wins_over_the_ideal_one(self, qapp, tmp_path) -> None:
        install(tmp_path, "kb-whisper-medium-ct2")
        _, c = make(qapp, tmp_path)
        c.refreshModels()
        assert c.modelChoices["sv"] == "kb-whisper-medium-ct2"

    def test_choose_and_save_writes_host_models(self, qapp, tmp_path) -> None:
        settings, c = make(qapp, tmp_path)
        c.refreshModels()
        c.chooseModel("sv", "kb-whisper-medium-ct2")
        c.chooseModel("xx", "whatever")  # unknown languages are ignored
        assert settings.host_models_value() == {}  # nothing is saved before "Save"
        c.saveModels()
        assert settings.host_models_value() == {
            "sv": "kb-whisper-medium-ct2", "en": "whisper-large-v3-turbo-ct2"
        }
        assert c.needsModelChoice is False
        c.refreshModels()  # the picker is reachable again later and shows the saved choice
        assert c.modelChoices["sv"] == "kb-whisper-medium-ct2"

    def test_download_reuses_the_models_controller(self, qapp, tmp_path) -> None:
        models = FakeModels()
        _, c = make(qapp, tmp_path, models=models)
        c.refreshModels()
        c.downloadModel("kb-whisper-large-ct2")
        assert models.downloads == ["kb-whisper-large-ct2"]
        assert c.downloadProgress == {"kb-whisper-large-ct2": 0.0}
        models.rows = [{"id": "kb-whisper-large-ct2", "progress": 0.42, "downloading": True}]
        models.progressChanged.emit("kb-whisper-large-ct2")
        assert c.downloadProgress["kb-whisper-large-ct2"] == pytest.approx(0.42)
        models.rows = []  # finished: the picker rebuilds and the progress entry goes
        models.rowsChanged.emit()
        assert c.downloadProgress == {}


class TestTailscale:
    def ts(self, publish_ok=True, stderr="", serve=None):
        def run(argv, timeout):
            rest = argv[1:]
            if serve is not None and rest[:2] == ["serve", "status"]:
                return CommandOutput(0, json.dumps(serve))
            if rest[:2] == ["serve", "--bg"]:
                return CommandOutput(0 if publish_ok else 1, "", stderr)
            if rest == ["status", "--json"]:
                return CommandOutput(0, json.dumps(
                    {"BackendState": "Running", "Self": {"DNSName": NAME + "."}}))
            if rest[:2] == ["serve", "status"]:
                return CommandOutput(0, json.dumps({"Web": {
                    f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8765"}}}}}))
            return CommandOutput(0)

        return Tailscale(run=run, locate=lambda: "/usr/bin/tailscale")

    def test_publish_shows_the_public_url(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=self.ts())
        c.publish()
        assert c.publicUrl == f"https://{NAME}:8443"
        assert c.tailscaleMessage == "" and not c.tailscaleBusy

    def test_the_url_follows_the_public_port_setting(self, qapp, tmp_path) -> None:
        settings, c = make(qapp, tmp_path, tailscale=self.ts())
        settings.hostPublicPort = 443
        c.publish()
        assert c.publicUrl == f"https://{NAME}"
        settings.hostPublicPort = 12345  # only 443, 8443 and 10000 are accepted
        assert settings.host_public_port_value() == 443

    def test_an_occupied_public_port_warns_and_needs_a_confirm(self, qapp, tmp_path) -> None:
        busy = {"Web": {f"{NAME}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9000"}}}}}
        _, c = make(qapp, tmp_path, tailscale=self.ts(serve=busy))
        c.publish()
        assert c.publicUrl == "" and c.tailscaleCode == "port_in_use"
        assert "8443" in c.tailscaleMessage and "http://127.0.0.1:9000" in c.tailscaleMessage
        assert c.tailscaleDetail == "http://127.0.0.1:9000"
        c.publishOverwrite()
        assert c.publicUrl == f"https://{NAME}:8443" and c.tailscaleCode == ""

    def test_unpublish_clears_it(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=self.ts())
        c.publish()
        c.unpublish()
        assert c.publicUrl == ""

    def test_status_is_read_on_open(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=self.ts())
        c.refreshTailscale()
        assert c.publicUrl == f"https://{NAME}:8443" and c.tailscaleInstalled

    def test_missing_tailscale_is_said_plainly(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=Tailscale(run=None, locate=lambda: None))
        c.refreshTailscale()
        assert c.tailscaleInstalled is False
        c.publish()
        assert c.tailscaleCode == "tool_missing" and "not found" in c.tailscaleMessage

    def test_access_denied_offers_the_operator_command(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=self.ts(False, "Access denied: serve denied"))
        c.publish()
        assert c.tailscaleCode == "access_denied"
        assert c.operatorCommand == "sudo tailscale set --operator=$USER"
        assert c.publicUrl == ""

    def test_https_disabled_points_to_the_dns_admin_page(self, qapp, tmp_path) -> None:
        denied = "HTTPS is not enabled on your tailnet"
        _, c = make(qapp, tmp_path, tailscale=self.ts(False, denied))
        c.publish()
        assert c.tailscaleCode == "https_disabled"
        assert c.tailscaleHelpUrl == "https://login.tailscale.com/admin/dns"

    def test_serve_disabled_only_links_to_tailscale_itself(self, qapp, tmp_path) -> None:
        _, c = make(qapp, tmp_path, tailscale=self.ts(
            False, "Serve is not enabled on your tailnet. Visit https://login.tailscale.com/f/serve"))
        c.publish()
        assert c.tailscaleHelpUrl == "https://login.tailscale.com/f/serve"
        _, c = make(qapp, tmp_path, tailscale=self.ts(
            False, "Serve is not enabled. Visit https://evil.example/f/serve"))
        c.publish()
        assert c.tailscaleHelpUrl == "https://login.tailscale.com/admin/dns"

    def test_copy_text_uses_the_clipboard(self, qapp, tmp_path) -> None:
        copied: list[str] = []
        _, c = make(qapp, tmp_path, copied=copied)
        assert c.copyText("sudo tailscale set --operator=$USER")
        assert copied == ["sudo tailscale set --operator=$USER"]


class TestService:
    def test_install_stops_the_in_app_host_first_then_restarts_the_detection(
        self, qapp, tmp_path, qtbot
    ) -> None:
        host, service = FakeHost(running=True), FakeService()
        settings, c = make(qapp, tmp_path, host=host, service=service)
        settings.hostEnabled = True
        c.setServiceEnabled(True)
        qtbot.waitUntil(lambda: host.log == ["stop", "start"], timeout=2000)
        assert service.calls == ["install"] and c.serviceStatus == "running"
        assert c.serviceMessage == "" and not c.serviceBusy

    def test_uninstall_hands_the_port_back(self, qapp, tmp_path, qtbot) -> None:
        host, service = FakeHost(), FakeService()
        service.status = ServiceStatus(True, installed=True, enabled=True, active=True)
        settings, c = make(qapp, tmp_path, host=host, service=service)
        settings.hostEnabled = True
        c.setServiceEnabled(False)
        qtbot.waitUntil(lambda: host.log == ["start"], timeout=2000)
        assert service.calls == ["uninstall"] and c.serviceStatus == "not_installed"

    def test_the_in_app_host_is_not_restarted_when_host_mode_is_off(
        self, qapp, tmp_path, qtbot
    ) -> None:
        host = FakeHost()
        _, c = make(qapp, tmp_path, host=host)
        c.setServiceEnabled(True)
        qapp.processEvents()
        assert host.log == []

    @pytest.mark.parametrize("code", ["tool_missing", "command_failed", "write_failed",
                                      "unsupported"])
    def test_result_codes_become_translated_messages_not_raw_text(
        self, qapp, tmp_path, code
    ) -> None:
        service = FakeService()
        service.result = ServiceResult(False, code, "raw tool output: secret path /home/x")
        _, c = make(qapp, tmp_path, service=service)
        c.setServiceEnabled(True)
        assert c.serviceMessage and "raw tool output" not in c.serviceMessage
        assert c.serviceStatus == "not_installed"

    def test_restart_uses_the_service_module_and_refreshes(self, qapp, tmp_path) -> None:
        service = FakeService()
        service.status = ServiceStatus(True, installed=True, enabled=True, active=True)
        _, c = make(qapp, tmp_path, service=service)
        c.restartService()
        assert service.calls == ["restart"]
        assert c.serviceStatus == "running" and c.serviceMessage == "" and not c.serviceBusy

    def test_failed_restart_is_a_translated_message(self, qapp, tmp_path) -> None:
        service = FakeService()
        service.result = ServiceResult(False, "command_failed", "raw output")
        _, c = make(qapp, tmp_path, service=service)
        c.restartService()
        assert c.serviceMessage and "raw output" not in c.serviceMessage

    def test_status_values(self, qapp, tmp_path) -> None:
        service = FakeService()
        _, c = make(qapp, tmp_path, service=service)
        c.refreshService()
        assert c.serviceStatus == "not_installed"
        service.status = ServiceStatus(True, installed=True, active=False)
        c.refreshService()
        assert c.serviceStatus == "stopped"
        service.status = ServiceStatus(False)
        c.refreshService()
        assert c.serviceStatus == "unsupported"

    def test_linger_hint_is_linux_only(self, qapp, tmp_path) -> None:
        _, linux = make(qapp, tmp_path, platform="linux")
        _, mac = make(qapp, tmp_path, platform="darwin")
        assert linux.lingerCommand == "loginctl enable-linger $USER"
        assert mac.lingerCommand == ""


class TestProofreadSummary:
    def test_names_the_provider_in_use(self, qapp, tmp_path, monkeypatch) -> None:
        from viska.core import secrets

        monkeypatch.setattr(secrets, "get_key_guarded", lambda account: None)
        settings, c = make(qapp, tmp_path)
        assert "local Ollama" in c.proofreadSummary
        assert c.proofreadSummary == "Automatic → local Ollama (no Ollama Cloud key stored)."
        settings.hostProofreadProvider = "ollama_cloud"
        assert "Ollama Cloud (deepseek-v4.1-flash:1017)" in c.proofreadSummary
        assert "No Ollama Cloud key" in c.proofreadSummary
        monkeypatch.setattr(secrets, "get_key_guarded", lambda account: "k")
        assert "No Ollama Cloud key" not in c.proofreadSummary
        settings.hostProofreadProvider = "auto"
        assert c.proofreadSummary == (
            "Automatic → Ollama Cloud (deepseek-v4.1-flash:1017) (Ollama Cloud key found)."
        )
        settings.hostProofreadProvider = "local"
        assert c.proofreadSummary == "Proofreading uses local Ollama."

    def test_change_signal_follows_the_setting(self, qapp, tmp_path) -> None:
        settings, c = make(qapp, tmp_path)
        seen: list[bool] = []
        c.proofreadChanged.connect(lambda: seen.append(True))
        settings.hostProofreadProvider = "local"
        assert seen == [True]
