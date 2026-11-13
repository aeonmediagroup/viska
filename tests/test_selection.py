"""Platform-mocked selection capture; no native keyboard events are sent."""

from types import SimpleNamespace

import pytest

import viska.core.selection as selection


@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("case", ["changed", "unchanged", "self", "modifiers"])
def test_native_selection(platform, case, monkeypatch, qtbot) -> None:
    monkeypatch.setattr(selection.sys, "platform", platform)
    prefix = "_mac" if platform == "darwin" else "_windows"
    held = [case == "modifiers"]
    counts = [0]
    copies = []
    monkeypatch.setattr(selection, prefix + "_modifiers_down", lambda: held[0])
    monkeypatch.setattr(selection, prefix + "_self_focused", lambda: case == "self")
    monkeypatch.setattr(selection, prefix + "_clipboard_count", lambda: counts[0])

    def copy() -> None:
        copies.append(True)
        if case in ("changed", "modifiers"):
            counts[0] += 1

    monkeypatch.setattr(selection, prefix + "_copy", copy)
    if platform == "darwin":
        monkeypatch.setattr(selection, "_mac_clipboard_text", lambda: "Selected")
    else:
        monkeypatch.setattr(selection.QGuiApplication, "clipboard", lambda: SimpleNamespace(
            text=lambda: "Selected"))
    grabber = selection.SelectionGrabber()
    result = []
    grabber.finished.connect(lambda *args: result.append(args))
    request_id = grabber.request()
    if case == "modifiers":
        qtbot.wait(65)
        assert not copies
        held[0] = False
    qtbot.waitUntil(lambda: bool(result), timeout=2500)
    assert result == [(request_id, "Selected" if case in ("changed", "modifiers") else "",
                       "self" if case == "self" else "empty" if case == "unchanged" else "")]
    assert len(copies) == (0 if case == "self" else 1)


def test_x11_selection(monkeypatch, qtbot) -> None:
    monkeypatch.setattr(selection.sys, "platform", "linux")
    monkeypatch.setattr(selection, "_linux_self_focused", lambda: False)
    monkeypatch.setenv("DISPLAY", ":2")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(selection.QGuiApplication, "clipboard", lambda: SimpleNamespace(
        text=lambda mode: "Primary" if mode == selection.QClipboard.Mode.Selection else ""))
    grabber = selection.SelectionGrabber()
    result = []
    grabber.finished.connect(lambda *args: result.append(args))
    grabber.request()
    qtbot.waitUntil(lambda: bool(result))
    assert result[0][1:] == ("Primary", "")


@pytest.mark.parametrize("case", ["ok", "empty", "missing", "failed"])
def test_wayland_selection(case, monkeypatch, qtbot) -> None:
    monkeypatch.setattr(selection.sys, "platform", "linux")
    monkeypatch.setattr(selection, "_linux_self_focused", lambda: False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setattr(
        selection.shutil, "which", lambda name: None if case == "missing" else "/wl-paste"
    )
    monkeypatch.setattr(selection.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        stdout=b"Primary" if case == "ok" else b"", returncode=1 if case == "failed" else 0))
    grabber = selection.SelectionGrabber()
    result = []
    grabber.finished.connect(lambda *args: result.append(args))
    grabber.request()
    qtbot.waitUntil(lambda: bool(result))
    assert result[0][1:] == {
        "ok": ("Primary", ""), "empty": ("", "empty"),
        "missing": ("", "unsupported"), "failed": ("", "unsupported"),
    }[case]


def test_linux_own_window_does_not_read_selection(monkeypatch, qtbot) -> None:
    monkeypatch.setattr(selection.sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":2")
    monkeypatch.setattr(selection, "_linux_self_focused", lambda: True)
    grabber = selection.SelectionGrabber()
    result = []
    grabber.finished.connect(lambda *args: result.append(args))
    grabber.request()
    qtbot.waitUntil(lambda: bool(result))
    assert result[0][1:] == ("", "self")
