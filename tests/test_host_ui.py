"""Host mode B5: the host settings page and the client polish, loaded offscreen."""

from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QMetaObject, QObject, qInstallMessageHandler
from test_app_shell import clean_up_shells, make_shell  # noqa: F401  (autouse cleanup)
from test_remote_engine import fake_keyring  # noqa: F401

from viska.core import secrets
from viska.host.models import HostGpuInfo
from viska.host.tailscale import CommandOutput, Tailscale

NAME = "my-pc.tail1234.ts.net"
TOKEN = "ui-test-token-0123456789"


@pytest.fixture
def qml_warnings():
    """QML warnings raised while the test runs (binding loops, TypeErrors, ...)."""
    seen: list[str] = []
    previous = qInstallMessageHandler(lambda mode, context, message: seen.append(message))
    yield seen
    qInstallMessageHandler(previous)


def problems(seen: list[str]) -> list[str]:
    return [m for m in seen if "Main.qml" in m and "raise()" not in m]


def fake_tailscale() -> Tailscale:
    def run(argv, timeout):
        rest = argv[1:]
        if rest == ["status", "--json"]:
            return CommandOutput(0, json.dumps(
                {"BackendState": "Running", "Self": {"DNSName": NAME + "."}}))
        return CommandOutput(0)

    return Tailscale(run=run, locate=lambda: "/usr/bin/tailscale")


def open_host_dialog(shell, qapp):
    window = shell.window
    settings_window = window.findChild(QObject, "settingsDialog")
    dialog = window.findChild(QObject, "hostDialog")
    assert dialog is not None
    dialog.setProperty("ownerWindow", settings_window)
    call(settings_window, "open")
    call(dialog, "open")
    qapp.processEvents()
    return window, dialog


def click(item) -> None:
    assert QMetaObject.invokeMethod(item, "click")


def call(obj, method: str) -> None:
    """QML-defined objects are not always wrapped with their methods: go via the metaobject."""
    assert QMetaObject.invokeMethod(obj, method)


def find_item(root, name: str):
    """A visual item by objectName; Repeater delegates are not in the QObject tree."""
    if root.objectName() == name:
        return root
    for child in root.childItems():
        found = find_item(child, name)
        if found is not None:
            return found
    return None


class TestHostDialog:
    def test_all_new_dialogs_open_cleanly(self, qapp, tmp_path, qml_warnings) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        settings_window = window.findChild(QObject, "settingsDialog")
        call(settings_window, "open")
        for name in ("hostDialog", "hostModelsDialog", "hostRenewDialog", "remoteHostDialog"):
            dialog = window.findChild(QObject, name)
            assert dialog is not None, name
            dialog.setProperty("ownerWindow", settings_window)
            call(dialog, "open")
            qapp.processEvents()
            assert dialog.property("visible") is True, name
            call(dialog, "close")
            qapp.processEvents()
        assert problems(qml_warnings) == []

    def test_button_among_the_settings_sub_pages_opens_it(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        call(window.findChild(QObject, "settingsDialog"), "open")
        button = window.findChild(QObject, "hostModeButton")
        assert button is not None and button.property("text") == "Host mode – share GPU"
        click(button)
        qapp.processEvents()
        assert window.findChild(QObject, "hostDialog").property("visible") is True

    def test_first_time_switch_on_shows_the_model_picker(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.host._probe = lambda port: None
        shell.host._factory = lambda engines, settings: _NoServer()
        shell.hostSetup._gpu_probe = lambda: HostGpuInfo("cuda", 32607, name="NVIDIA RTX 5090")
        window, dialog = open_host_dialog(shell, qapp)
        picker = window.findChild(QObject, "hostModelsDialog")
        assert picker.property("visible") is False
        switch = window.findChild(QObject, "hostEnabledSwitch")
        if not switch.property("enabled"):
            pytest.skip("host extra is not installed")
        click(switch)
        qapp.processEvents()
        assert shell.settings.hostEnabled is True
        assert picker.property("visible") is True
        assert shell.hostSetup.gpuLabel == "NVIDIA RTX 5090 · 32 GB"
        overlay = picker.property("contentItem")
        assert find_item(overlay, "hostModelBox_sv") is not None
        assert find_item(overlay, "hostModelBox_en") is not None
        click(window.findChild(QObject, "hostModelsSaveButton"))
        qapp.processEvents()
        assert shell.settings.host_models_value() == {
            "sv": "kb-whisper-large-ct2", "en": "whisper-large-v3-turbo-ct2"
        }
        assert picker.property("visible") is False

    def test_no_picker_when_models_are_already_chosen(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.host._probe = lambda port: None
        shell.host._factory = lambda engines, settings: _NoServer()
        shell.settings.set_host_model("sv", "kb-whisper-medium-ct2")
        window, _ = open_host_dialog(shell, qapp)
        switch = window.findChild(QObject, "hostEnabledSwitch")
        if not switch.property("enabled"):
            pytest.skip("host extra is not installed")
        click(switch)
        qapp.processEvents()
        assert window.findChild(QObject, "hostModelsDialog").property("visible") is False

    def test_token_is_masked_until_shown_and_hidden_again_on_close(
        self, qapp, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setenv("VISKA_HOST_TOKEN", TOKEN)
        shell = make_shell(qapp, tmp_path)
        window, dialog = open_host_dialog(shell, qapp)
        assert dialog.property("tokenShown") == ""
        click(window.findChild(QObject, "hostShowTokenButton"))
        assert dialog.property("tokenShown") == TOKEN
        call(dialog, "close")
        qapp.processEvents()
        assert dialog.property("tokenShown") == ""

    def test_public_port_dropdown_and_restart_button_exist(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        window, dialog = open_host_dialog(shell, qapp)
        box = window.findChild(QObject, "hostPublicPortBox")
        assert box is not None and box.property("currentIndex") == 1  # 8443
        assert box.property("count") == 3
        assert window.findChild(QObject, "hostRestartServiceButton") is not None
        assert dialog.property("tokenRenewed") is False

    def test_renewing_asks_first(self, qapp, tmp_path, monkeypatch) -> None:
        monkeypatch.delenv("VISKA_HOST_TOKEN", raising=False)
        shell = make_shell(qapp, tmp_path)
        rotated: list[bool] = []
        shell.host.rotateToken = lambda: rotated.append(True) or True  # type: ignore[method-assign]
        window, _ = open_host_dialog(shell, qapp)
        confirm = window.findChild(QObject, "hostRenewDialog")
        click(window.findChild(QObject, "hostRenewTokenButton"))
        qapp.processEvents()
        assert confirm.property("visible") is True and rotated == []

    def test_pairing_code_only_after_publishing_and_only_on_request(
        self, qapp, tmp_path, monkeypatch, qtbot
    ) -> None:
        pytest.importorskip("segno")
        monkeypatch.setenv("VISKA_HOST_TOKEN", TOKEN)
        shell = make_shell(qapp, tmp_path)
        shell.hostSetup._tailscale = fake_tailscale()
        shell.hostSetup._spawn = lambda work: work()
        window, dialog = open_host_dialog(shell, qapp)
        show = window.findChild(QObject, "hostShowPairingButton")
        assert show.property("enabled") is False  # not published yet
        assert dialog.property("qrSource") == ""
        click(window.findChild(QObject, "hostPublishButton"))
        qapp.processEvents()
        assert shell.hostSetup.publicUrl == f"https://{NAME}:8443"
        assert show.property("enabled") is True
        assert dialog.property("qrSource") == ""  # published, but the secret stays hidden
        click(show)
        qapp.processEvents()
        assert dialog.property("qrSource").startswith("data:image/png;base64,")
        image = window.findChild(QObject, "hostPairingQr")
        qtbot.waitUntil(lambda: image.property("progress") == 1.0, timeout=3000)  # loaded
        call(dialog, "close")
        qapp.processEvents()
        assert dialog.property("qrSource") == ""

    def test_renders_english_and_swedish(self, qapp, tmp_path, qtbot) -> None:
        for language in ("en", "sv"):
            shell = make_shell(qapp, tmp_path / language)
            shell.settings.language = language
            _, dialog = open_host_dialog(shell, qapp)
            qtbot.waitUntil(lambda d=dialog: d.property("visible") is True)
            image = shell.window.findChild(QObject, "settingsDialog").grabWindow()
            assert not image.isNull()
            assert image.save(str(tmp_path / f"host-{language}.png"))
        assert dialog.property("title") == "Värdläge – dela GPU"
        shell.settings.language = "en"  # the translator is process-wide: do not leak Swedish


class _NoServer:
    """A do-nothing server so that switching host mode on never binds a port."""

    port = 8765
    is_running = True

    class stats:  # noqa: N801
        requests = 0
        errors = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class TestClientPolish:
    def choose_remote(self, window, qapp) -> None:
        box = window.findChild(QObject, "engineBox")
        # Pick "Remote GPU (Viska host)" the way the user does.
        model = box.property("model")
        position = [m["value"] for m in model].index("remote-host")
        box.setProperty("currentIndex", position)
        box.activated.emit(position)
        qapp.processEvents()

    def test_selecting_the_remote_engine_opens_the_dialog_when_unconfigured(
        self, qapp, tmp_path, fake_keyring  # noqa: F811
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        window = shell.window
        dialog = window.findChild(QObject, "remoteHostDialog")
        assert dialog.property("visible") is False
        self.choose_remote(window, qapp)
        assert shell.settings.engine_value() == "remote-host"
        assert dialog.property("visible") is True

    def test_no_dialog_when_address_and_token_exist(
        self, qapp, tmp_path, fake_keyring  # noqa: F811
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.remoteHostUrl = "https://gpu.ts.net"
        secrets.set_remote_host_token("https://gpu.ts.net", "t")
        window = shell.window
        self.choose_remote(window, qapp)
        assert window.findChild(QObject, "remoteHostDialog").property("visible") is False

    def test_missing_token_alone_also_opens_it(
        self, qapp, tmp_path, fake_keyring  # noqa: F811
    ) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.remoteHostUrl = "https://gpu.ts.net"
        window = shell.window
        self.choose_remote(window, qapp)
        assert window.findChild(QObject, "remoteHostDialog").property("visible") is True

    def test_pasting_a_pairing_link_fills_address_and_token(
        self, qapp, tmp_path, fake_keyring  # noqa: F811
    ) -> None:
        from PySide6.QtGui import QGuiApplication

        from viska.host.pairing import build_pair_link

        shell = make_shell(qapp, tmp_path)
        window = shell.window
        dialog = window.findChild(QObject, "remoteHostDialog")
        call(dialog, "open")
        qapp.processEvents()
        field = window.findChild(QObject, "hostUrlField")
        QGuiApplication.clipboard().setText(
            build_pair_link("https://gpu.tailnet.ts.net:8765", "pasted-token")
        )
        field.forceActiveFocus()
        assert QMetaObject.invokeMethod(field, "paste")
        qapp.processEvents()
        assert shell.settings.remote_host_url_value() == "https://gpu.tailnet.ts.net:8765"
        assert secrets.get_remote_host_token("https://gpu.tailnet.ts.net:8765") == "pasted-token"
        assert field.property("text") == "https://gpu.tailnet.ts.net:8765"
        assert shell.remoteHost.hasToken

    def test_dialog_offers_host_proofreading(self, qapp, tmp_path) -> None:
        shell = make_shell(qapp, tmp_path)
        shell.settings.remoteProofreadWhere = "host"
        window = shell.window
        dialog = window.findChild(QObject, "remoteHostDialog")
        call(dialog, "open")
        qapp.processEvents()
        assert shell.settings.remoteProofreadWhere == "host"
        assert dialog.property("visible") is True
