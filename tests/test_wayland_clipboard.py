"""Wayland clipboard ownership regressions without a compositor dependency."""

from __future__ import annotations

from typing import Any

import pytest

import viska.core.inject.backends as backends


class FakeClipboard:
    def __init__(self, reject_writes: bool = False) -> None:
        self.reject_writes = reject_writes
        self.writes: list[str] = []

    def setText(self, text: str) -> None:
        if self.reject_writes:
            raise AssertionError("background Qt clipboard write")
        self.writes.append(text)


class FakeReply:
    def __init__(self, arguments: list[str] | None = None, error: bool = False) -> None:
        self._arguments = arguments or []
        self._error = error

    def type(self) -> str:
        return "error" if self._error else "reply"

    def arguments(self) -> list[str]:
        return self._arguments


class FakeMessage:
    class MessageType:
        ErrorMessage = "error"

    created: list[FakeMessage] = []

    def __init__(self, method: str) -> None:
        self.method = method
        self.auto_start: bool | None = None
        self.arguments: list[str] = []

    @classmethod
    def createMethodCall(cls, service: str, path: str, interface: str, method: str) -> FakeMessage:
        assert (service, path, interface) == (
            "org.kde.klipper",
            "/klipper",
            "org.kde.klipper.klipper",
        )
        message = cls(method)
        cls.created.append(message)
        return message

    def setAutoStartService(self, enabled: bool) -> None:
        self.auto_start = enabled

    def setArguments(self, arguments: list[str]) -> None:
        self.arguments = arguments


class FakeBus:
    def __init__(self, replies: list[FakeReply | Exception]) -> None:
        self.replies = iter(replies)
        self.calls: list[tuple[FakeMessage, Any, int]] = []

    def call(self, message: FakeMessage, mode: Any, timeout_ms: int) -> FakeReply:
        self.calls.append((message, mode, timeout_ms))
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def wayland(monkeypatch):
    monkeypatch.setattr(backends.sys, "platform", "linux")
    monkeypatch.setattr(backends, "session_type", lambda: "wayland")


def test_klipper_publishes_unicode_multiline_without_qt_write(wayland, monkeypatch) -> None:
    text = "första raden\nandra raden — räksmörgås\n"
    clipboard = FakeClipboard(reject_writes=True)
    bus = FakeBus([FakeReply(), FakeReply([text])])
    FakeMessage.created = []
    monkeypatch.setattr(backends, "_klipper_dbus", lambda: (bus, FakeMessage, "block"))
    monkeypatch.setattr(backends.QGuiApplication, "clipboard", lambda: clipboard)

    assert backends.prepare_clipboard_for_paste(text)
    assert clipboard.writes == []
    calls = [(message.method, message.arguments, message.auto_start) for message, _, _ in bus.calls]
    assert calls == [
        ("setClipboardContents", [text], False),
        ("getClipboardContents", [], False),
    ]
    assert all(timeout == 500 for _, _, timeout in bus.calls)


def test_manual_wayland_copy_uses_the_same_external_owner(wayland, monkeypatch) -> None:
    clipboard = FakeClipboard(reject_writes=True)
    monkeypatch.setattr(backends, "_publish_wayland_clipboard", lambda text: True)
    monkeypatch.setattr(backends.QGuiApplication, "clipboard", lambda: clipboard)

    assert backends.set_clipboard("manual copy")
    assert clipboard.writes == []


@pytest.mark.parametrize("case", ("absent", "error", "timeout", "mismatch"))
def test_klipper_failures_fall_back_to_wl_clipboard(wayland, monkeypatch, case: str) -> None:
    text = "exact\nUnicode — åäö"
    clipboard = FakeClipboard(reject_writes=True)
    monkeypatch.setattr(backends.QGuiApplication, "clipboard", lambda: clipboard)
    if case == "absent":
        monkeypatch.setattr(backends, "_klipper_dbus", lambda: None)
    elif case == "error":
        monkeypatch.setattr(
            backends,
            "_klipper_dbus",
            lambda: (FakeBus([FakeReply(error=True)]), FakeMessage, "block"),
        )
    elif case == "timeout":
        monkeypatch.setattr(
            backends,
            "_klipper_dbus",
            lambda: (FakeBus([TimeoutError()]), FakeMessage, "block"),
        )
    else:
        monkeypatch.setattr(
            backends,
            "_klipper_dbus",
            lambda: (
                FakeBus([FakeReply(), FakeReply(["previous selection"])]), FakeMessage, "block"
            ),
        )
    wl_calls: list[str] = []
    monkeypatch.setattr(
        backends, "_publish_wl_clipboard", lambda value: wl_calls.append(value) or True
    )

    assert backends.prepare_clipboard_for_paste(text)
    assert wl_calls == [text]
    assert clipboard.writes == []


def test_failed_paste_preparation_does_not_queue_qt_write_before_retry(
    wayland, monkeypatch
) -> None:
    clipboard = FakeClipboard()
    monkeypatch.setattr(backends, "_publish_klipper_clipboard", lambda text: False)
    monkeypatch.setattr(backends, "_publish_wl_clipboard", lambda text: False)
    monkeypatch.setattr(backends.QGuiApplication, "clipboard", lambda: clipboard)

    assert not backends.prepare_clipboard_for_paste("background text")
    assert clipboard.writes == []
    assert not backends.set_clipboard("manual copy")
    assert clipboard.writes == ["manual copy"]


def test_non_wayland_klipper_helper_never_imports_or_calls_dbus(monkeypatch) -> None:
    monkeypatch.setattr(backends.sys, "platform", "darwin")
    monkeypatch.setattr(backends, "_klipper_dbus", lambda: pytest.fail("DBus imported"))

    assert backends._publish_klipper_clipboard("text") is None


def test_prepared_backends_do_not_republish_clipboard(monkeypatch) -> None:
    commands: list[list[str]] = []
    notifications: list[tuple[str, str]] = []
    monkeypatch.setattr(backends, "prepare_clipboard_for_paste", lambda text: pytest.fail(text))
    monkeypatch.setattr(backends, "_run", lambda command: commands.append(command) or True)

    assert backends.YdotoolBackend().inject_prepared("already copied")
    clipboard = backends.ClipboardBackend(lambda title, body: notifications.append((title, body)))
    assert clipboard.inject_prepared("already copied")

    assert commands == [["ydotool", "key", "29:1", "47:1", "47:0", "29:0"]]
    assert len(notifications) == 1
