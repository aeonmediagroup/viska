"""Foreground application detection: platform parsers and KWin request isolation."""

import json
from types import SimpleNamespace

import pytest

import viska.core.appident as appident


@pytest.mark.parametrize(("platform", "env", "expected"), [
    ("darwin", {}, True), ("win32", {}, True), ("linux", {"DISPLAY": ":0"}, True),
    ("linux", {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-1"}, False),
    ("linux", {"HYPRLAND_INSTANCE_SIGNATURE": "instance"}, True),
    ("linux", {"SWAYSOCK": "/socket"}, True),
    ("linux", {"WAYLAND_DISPLAY": "wayland-1", "XDG_CURRENT_DESKTOP": "KDE"}, True),
    ("linux", {"WAYLAND_DISPLAY": "wayland-1", "XDG_CURRENT_DESKTOP": "GNOME"}, False),
])
def test_supported(monkeypatch, platform, env, expected) -> None:
    monkeypatch.setattr(appident.sys, "platform", platform)
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK",
                 "XDG_CURRENT_DESKTOP"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert appident.supported() is expected


def test_macos_frontmost(monkeypatch) -> None:
    app = SimpleNamespace(processIdentifier=lambda: 41, bundleIdentifier=lambda: "com.chat")
    workspace = SimpleNamespace(frontmostApplication=lambda: app)
    kit = SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace))
    monkeypatch.setattr(appident.importlib, "import_module", lambda _: kit)
    monkeypatch.setattr(appident.os, "getpid", lambda: 42)
    assert appident._macos_app() == "com.chat"
    monkeypatch.setattr(appident.os, "getpid", lambda: 41)
    assert appident._macos_app() == ""


@pytest.mark.parametrize(("env", "outputs", "expected"), [
    ({"HYPRLAND_INSTANCE_SIGNATURE": "instance"}, ['{"class":"Slack"}'], "Slack"),
    ({"SWAYSOCK": "/socket"}, [json.dumps({"nodes": [{"focused": True,
                                              "window_properties": {"class": "Firefox"}}]})],
     "Firefox"),
    ({"DISPLAY": ":0"}, ["_NET_ACTIVE_WINDOW(WINDOW): window id # 0x1234",
                          'WM_CLASS(STRING) = "slack", "Slack"'], "Slack"),
])
def test_linux_parsers(monkeypatch, env, outputs, expected) -> None:
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=outputs.pop(0))

    monkeypatch.setattr(appident.subprocess, "run", fake_run)
    assert appident._linux_app() == expected
    assert all(0 < kwargs["timeout"] <= 1 for _, kwargs in calls)


def test_kwin_nonce_and_script(qapp, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(appident.platformdirs, "user_cache_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(appident.secrets, "token_hex", lambda _: "cafe1234")
    probe = appident.ActiveAppProbe()
    calls = []
    probe._dbus_call = lambda path, interface, method, args, callback: calls.append(
        (path, interface, method, args, callback))
    results = []
    probe.detected.connect(lambda request_id, app_id: results.append((request_id, app_id)))
    probe._request_kwin(17)
    script = (tmp_path / "viska-active-app-cafe1234.js").read_text()
    assert '"ReportActiveApp", "cafe1234"' in script
    assert calls[0][:3] == ("/Scripting", "org.kde.kwin.Scripting", "loadScript")
    calls[0][4]([23])
    assert calls[1][0] == "/Scripting/Script23"
    probe.report_active_app("wrong", "Slack")
    assert results == []
    probe.report_active_app("cafe1234", "Slack")
    assert results == [(17, "Slack")]
    assert calls[-1][2] == "unloadScript"
    assert not (tmp_path / "viska-active-app-cafe1234.js").exists()


def test_probe_filters_self(qapp, monkeypatch) -> None:
    monkeypatch.setattr(appident.sys, "platform", "darwin")
    monkeypatch.setattr(appident, "_macos_app", lambda: "se.idealvision.viska")
    probe = appident.ActiveAppProbe()
    results = []
    probe.detected.connect(lambda request_id, app_id: results.append((request_id, app_id)))
    assert probe.request() == 1
    assert results == [(1, "")]


def test_windows_foreground_process_and_handle_cleanup(monkeypatch) -> None:
    import ctypes

    class Function:
        def __init__(self, value):
            self.value = value
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.value(*args)

    pid = 12345
    closed = []

    def foreground_pid(_hwnd, pointer):
        pointer._obj.value = pid
        return 1

    def process_name(_handle, _flags, buffer, length):
        buffer.value = r"C:\Program Files\Slack\SLACK.exe"
        length._obj.value = len(buffer.value)
        return 1

    user32 = SimpleNamespace(GetForegroundWindow=Function(lambda: 7),
                             GetWindowThreadProcessId=Function(foreground_pid))
    kernel32 = SimpleNamespace(OpenProcess=Function(lambda *_args: 11),
                               QueryFullProcessImageNameW=Function(process_name),
                               CloseHandle=Function(lambda handle: closed.append(handle)))
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, **_kwargs: {
        "user32": user32, "kernel32": kernel32
    }[name], raising=False)
    monkeypatch.setattr(appident.os, "getpid", lambda: 98765)
    assert appident._windows_app() == "slack"
    assert closed == [11]
    monkeypatch.setattr(appident.os, "getpid", lambda: pid)
    assert appident._windows_app() == ""
    assert closed == [11]


def test_kwin_falls_back_to_kde5_script_path(qapp, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(appident.platformdirs, "user_cache_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(appident.secrets, "token_hex", lambda _: "1234")
    probe = appident.ActiveAppProbe()
    calls = []
    probe._dbus_call = lambda path, interface, method, args, callback: calls.append(
        (path, method, callback))
    probe._request_kwin(1)
    calls[0][2]([9])
    calls[1][2](None)
    assert calls[2][:2] == ("/9", "run")
    probe.report_active_app("1234", "viska")
    assert not (tmp_path / "viska-active-app-1234.js").exists()
