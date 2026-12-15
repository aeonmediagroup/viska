"""Portable regression tests for the Windows x64 preview surface."""

from __future__ import annotations

import ctypes
import runpy
import struct
from pathlib import Path

import pytest

import viska.core.inject.windows as windows_inject
from viska.core.hotkeys.manager import HotkeyManager
from viska.core.hotkeys.windows import (
    WindowsHotkeyBackend,
    hotkey_message_matches,
    parse_windows_combo,
)
from viska.core.hotkeys.windows import _configure_user32 as configure_hotkey_user32
from viska.core.inject.base import InjectionLadder, InjectorBackend
from viska.core.inject.router import OutputRouter
from viska.core.inject.windows import (
    WindowsPasteBackend,
    _Input,
)
from viska.core.inject.windows import _configure_user32 as configure_inject_user32
from viska.core.settings import SettingsService
from viska.core.status import BackendStatus


def test_windows_hotkey_parser_requires_one_non_bare_key() -> None:
    assert parse_windows_combo("ctrl+alt+d") == (0x0003, ord("D"))
    assert parse_windows_combo("ctrl+shift+space") == (0x0006, 0x20)
    assert parse_windows_combo("ctrl+alt") is None
    assert parse_windows_combo("d") is None
    assert parse_windows_combo("ctrl+alt+unknown") is None


def test_hotkey_message_rejects_extra_modifiers() -> None:
    modifiers, virtual_key = parse_windows_combo("ctrl+alt+d") or (0, 0)
    matching = modifiers | (virtual_key << 16)
    extra_shift = (modifiers | 0x0004) | (virtual_key << 16)
    assert hotkey_message_matches(matching, modifiers, virtual_key)
    assert not hotkey_message_matches(extra_shift, modifiers, virtual_key)


def test_windows_hotkey_probe_reports_platform_and_invalid_shortcut(qapp, monkeypatch) -> None:
    backend = WindowsHotkeyBackend("ctrl+alt+d")
    monkeypatch.setattr("viska.core.hotkeys.windows.sys.platform", "linux")
    assert backend.probe().state == "unavailable"
    monkeypatch.setattr("viska.core.hotkeys.windows.sys.platform", "win32")
    assert backend.probe().usable
    invalid = WindowsHotkeyBackend("ctrl+alt")
    assert invalid.probe().state == "unavailable"


def test_windows_manager_has_no_linux_fallbacks(qapp, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("viska.core.hotkeys.manager.sys.platform", "win32")
    manager = HotkeyManager(SettingsService(tmp_path / "config.json"))
    assert [backend.id for backend in manager.backends] == ["windows"]
    assert manager.backends[0].capabilities.name == "TOGGLE"


def test_windows_message_loop_uses_kernel32_for_thread_id(qapp, monkeypatch) -> None:
    class User32:
        def PeekMessageW(self, *args):  # noqa: N802, ANN002
            return 0

        def RegisterHotKey(self, *args):  # noqa: N802, ANN002
            return True

        def GetMessageW(self, *args):  # noqa: N802, ANN002
            return 0

        def UnregisterHotKey(self, *args):  # noqa: N802, ANN002
            self.unregistered = True

    class Kernel32:
        @staticmethod
        def GetCurrentThreadId():  # noqa: N802
            return 4242

    backend = WindowsHotkeyBackend()
    user32 = User32()
    monkeypatch.setattr(backend, "_user32", lambda: user32)
    monkeypatch.setattr(backend, "_kernel32", lambda: Kernel32())

    backend._message_loop()

    assert backend._thread_id == 4242
    assert user32.unregistered


def test_windows_wrappers_configure_x64_safe_ctypes_signatures() -> None:
    class Procedure:
        def __call__(self, *args):  # noqa: ANN002
            return 0

    class User32:
        RegisterHotKey = Procedure()  # noqa: N815
        UnregisterHotKey = Procedure()  # noqa: N815
        PostThreadMessageW = Procedure()  # noqa: N815
        PeekMessageW = Procedure()  # noqa: N815
        GetMessageW = Procedure()  # noqa: N815
        SetWindowsHookExW = Procedure()  # noqa: N815
        UnhookWindowsHookEx = Procedure()  # noqa: N815
        CallNextHookEx = Procedure()  # noqa: N815
        GetForegroundWindow = Procedure()  # noqa: N815
        GetWindowThreadProcessId = Procedure()  # noqa: N815
        SendInput = Procedure()  # noqa: N815

    user32 = User32()
    configure_hotkey_user32(user32)
    configure_inject_user32(user32)

    assert user32.GetForegroundWindow.restype is windows_inject.wintypes.HWND
    assert user32.GetWindowThreadProcessId.argtypes[0] is windows_inject.wintypes.HWND
    assert user32.SendInput.argtypes[1] == ctypes.POINTER(_Input)
    assert user32.RegisterHotKey.argtypes[0] is windows_inject.wintypes.HWND
    assert user32.SetWindowsHookExW.restype is windows_inject.wintypes.HHOOK
    assert user32.CallNextHookEx.argtypes[0] is windows_inject.wintypes.HHOOK


def test_windows_paste_refuses_focus_change_without_touching_clipboard(monkeypatch) -> None:
    backend = WindowsPasteBackend()
    target = (101, 202)
    backend._target = target
    monkeypatch.setattr(backend, "_foreground_target", lambda: (303, 404))
    called: list[str] = []
    monkeypatch.setattr(
        windows_inject, "prepare_clipboard_for_paste", lambda text: called.append(text)
    )
    assert not backend.inject("do not paste")
    assert called == []


def test_windows_target_snapshot_can_be_detached_and_restored() -> None:
    backend = WindowsPasteBackend()
    target = (101, 202)
    backend._target = target

    assert backend.take_target() == target
    assert backend._target is None
    backend.set_target(target)
    assert backend._target == target


def test_windows_paste_requires_clipboard_commit_before_sendinput(monkeypatch) -> None:
    backend = WindowsPasteBackend()
    target = (101, 202)
    backend._target = target
    monkeypatch.setattr(backend, "_foreground_target", lambda: target)
    calls: list[object] = []
    monkeypatch.setattr(windows_inject, "prepare_clipboard_for_paste", lambda _text: False)
    monkeypatch.setattr(backend, "_user32", lambda: calls.append("user32"))
    assert not backend.inject("new transcript")
    assert calls == []


def test_windows_paste_sends_ctrl_v_only_to_captured_external_target(monkeypatch) -> None:
    class User32:
        def SendInput(self, count, inputs, input_size):  # noqa: N802, ANN001
            calls.append((count, input_size))
            return count

    backend = WindowsPasteBackend()
    target = (101, 202)
    backend._target = target
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(backend, "_foreground_target", lambda: target)
    monkeypatch.setattr(windows_inject, "prepare_clipboard_for_paste", lambda _text: True)
    monkeypatch.setattr(backend, "_user32", lambda: User32())
    assert backend.inject("paste this")
    assert calls and calls[0][0] == 4
    expected_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
    assert calls[0][1] == expected_size == ctypes.sizeof(_Input)
    assert backend._target is None


def test_windows_auto_paste_setting_gates_native_injection(qapp, tmp_path, monkeypatch) -> None:
    class RecordingBackend(InjectorBackend):
        id = "windows-paste"
        name = "Windows test"

        def __init__(self) -> None:
            super().__init__()
            self.calls: list[str] = []

        def probe(self) -> BackendStatus:
            return BackendStatus("ready", "test")

        def inject(self, text: str) -> bool:
            self.calls.append(text)
            return True

    settings = SettingsService(tmp_path / "config.json")
    settings.outputMode = "type"
    backend = RecordingBackend()
    ladder = InjectionLadder([backend])
    ladder.probe_all()
    notifications: list[tuple[str, str]] = []
    router = OutputRouter(
        settings, ladder, notify=lambda title, body: notifications.append((title, body))
    )
    monkeypatch.setattr("viska.core.inject.router.sys.platform", "win32")

    router.deliver("clipboard only")
    assert backend.calls == []
    assert notifications and "Ctrl+V" in notifications[0][1]
    settings.autoPaste = True
    router.deliver("paste this")
    assert backend.calls == ["paste this"]


def test_windows_packaging_and_ci_keep_the_preview_isolated() -> None:
    spec = Path("packaging/windows/viska.spec").read_text(encoding="utf-8")
    build = Path("packaging/windows/build_windows.py").read_text(encoding="utf-8")
    ci = Path(".github/workflows/packages.yml").read_text(encoding="utf-8")
    qml = Path("src/viska/ui/Main.qml").read_text(encoding="utf-8")

    assert 'name="Viska"' in spec
    assert '"viska/ui"' in spec and '"viska/data"' in spec
    assert '"viska/core/proofread/prompts"' in spec
    assert '"ApplicationServices"' in spec and '"evdev"' in spec
    assert 'collect_dynamic_libs("sounddevice")' in spec
    assert 'collect_dynamic_libs("onnxruntime")' in spec
    assert '"onnxruntime"' not in spec.split("excludes=", 1)[1]
    assert '"viska.ico"' in spec
    assert "ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)" in build
    assert 'DIST / "Viska"' in build and 'Viska-windows-x64' in build
    assert "compile_translations(I18N_DIR)" in build
    assert "runs-on: windows-latest" in ci
    windows_job = ci.split("\n  windows-preview:\n", 1)[1]
    assert "github.event_name == 'workflow_dispatch'" in windows_job
    assert "refs/tags" not in windows_job
    assert "paths:" not in windows_job
    assert "packaging/windows/build.ps1" in ci
    assert "smoke_installer.ps1" in ci
    smoke = Path("packaging/windows/smoke_installer.ps1").read_text(encoding="utf-8")
    assert "--smoke-test" in smoke
    assert "readonly property bool isWindows" in qml
    assert "Clipboard + optional auto-paste" in qml
    assert "No Windows accessibility permission is required" in qml
    assert "visible: root.isLinux" in qml


def test_windows_icon_writer_creates_an_ico_with_the_shared_png(tmp_path) -> None:
    pytest.importorskip("PIL.Image", reason="Pillow is a Windows packaging dependency")
    build = runpy.run_path("packaging/windows/build_windows.py")
    icon = tmp_path / "viska.ico"
    build["write_windows_icon"](icon)
    data = icon.read_bytes()
    assert data[:4] == b"\0\0\1\0"
    _reserved, _type, count = struct.unpack_from("<HHH", data)
    entries = (struct.unpack_from("<BB", data, 6 + 16 * index) for index in range(count))
    dimensions = {
        ((width or 256), (height or 256))
        for width, height in entries
    }
    assert dimensions == {(size, size) for size in build["ICON_SIZES"]}
