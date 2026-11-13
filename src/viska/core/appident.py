"""Capture the foreground application when dictation begins."""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import platformdirs
from PySide6.QtCore import QObject, Qt, QTimer, Signal


def supported() -> bool:
    if sys.platform in ("darwin", "win32"):
        return True
    if sys.platform != "linux":
        return False
    env = os.environ
    return bool(
        env.get("HYPRLAND_INSTANCE_SIGNATURE") or env.get("SWAYSOCK") or
        ("KDE" in env.get("XDG_CURRENT_DESKTOP", "").upper() and
         env.get("WAYLAND_DISPLAY")) or
        (env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"))
    )


def _macos_app() -> str:
    app = importlib.import_module("AppKit").NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None or app.processIdentifier() == os.getpid():
        return ""
    return str(app.bundleIdentifier() or "")


def _windows_app() -> str:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return ""
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
            return ""
        return Path(buffer.value.replace("\\", "/")).stem.lower()
    finally:
        kernel32.CloseHandle(handle)


def _run(command: list[str], timeout: float = 1) -> str:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                          check=True).stdout


def _sway_focused(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if node.get("focused"):
        properties = node.get("window_properties")
        return str(node.get("app_id") or (properties.get("class", "")
                                          if isinstance(properties, dict) else ""))
    for child in (node.get("nodes") or []) + (node.get("floating_nodes") or []):
        result = _sway_focused(child)
        if result:
            return result
    return ""


def _linux_app() -> str:
    env = os.environ
    if env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return str(json.loads(_run(["hyprctl", "activewindow", "-j"])).get("class") or "")
    if env.get("SWAYSOCK"):
        return _sway_focused(json.loads(_run(["swaymsg", "-t", "get_tree", "-r"])))
    if env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        root = _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"])
        match = re.search(r"\b0x[0-9a-fA-F]+\b", root)
        if not match or int(match.group(), 16) == 0:
            return ""
        result = _run(["xprop", "-id", match.group(), "WM_CLASS"], timeout=0.5)
        names = re.findall(r'"([^"\n]*)"', result)
        return names[1] if len(names) >= 2 else ""
    return ""


class ActiveAppProbe(QObject):
    detected = Signal(int, str)
    _worker_done = Signal(int, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._next_id = 0
        self._pending: dict[str, tuple[int, Path, str]] = {}
        self._watchers: set[Any] = set()
        self._worker_done.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    def request(self) -> int:
        self._next_id += 1
        request_id = self._next_id
        try:
            if not supported():
                self._finish(request_id, "")
            elif sys.platform == "darwin":
                self._finish(request_id, _macos_app())
            elif sys.platform == "win32":
                self._finish(request_id, _windows_app())
            elif (sys.platform == "linux" and
                  "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper() and
                  os.environ.get("WAYLAND_DISPLAY") and
                  not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and
                  not os.environ.get("SWAYSOCK")):
                self._request_kwin(request_id)
            else:
                threading.Thread(target=self._linux_worker, args=(request_id,),
                                 daemon=True).start()
        except Exception:
            for nonce, (pending_id, _path, _name) in tuple(self._pending.items()):
                if pending_id == request_id:
                    self._complete_kwin(nonce, "")
                    break
            else:
                self._finish(request_id, "")
        return request_id

    def _linux_worker(self, request_id: int) -> None:
        try:
            app = _linux_app()
        except Exception:
            app = ""
        self._worker_done.emit(request_id, app)

    def _finish(self, request_id: int, app: str) -> None:
        identifier = app.strip() if isinstance(app, str) else ""
        if identifier.casefold() in ("viska", "se.idealvision.viska"):
            identifier = ""
        self.detected.emit(request_id, identifier)

    def _dbus_call(self, path: str, interface: str, method: str,
                   args: list[Any], callback: Any) -> None:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher

        message = QDBusMessage.createMethodCall("org.kde.KWin", path, interface, method)
        message.setArguments(args)
        pending = QDBusConnection.sessionBus().asyncCall(message)
        watcher = QDBusPendingCallWatcher(pending, self)
        self._watchers.add(watcher)

        def finished(done: Any) -> None:
            self._watchers.discard(done)
            try:
                reply = done.reply()
                values = (reply.arguments() if reply.type() !=
                          QDBusMessage.MessageType.ErrorMessage else None)
                callback(values)
            except Exception:
                return
            finally:
                done.deleteLater()

        watcher.finished.connect(finished)

    def _request_kwin(self, request_id: int) -> None:
        nonce = secrets.token_hex(8)
        name = f"viska-active-app-{nonce}"
        if self._pending:
            # KWin callbacks are tied to the active recording. Never let an
            # older script report a new recording's app.
            for old_nonce in tuple(self._pending):
                self._complete_kwin(old_nonce, "")
        directory = Path(platformdirs.user_cache_dir("viska"))
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}.js"
        script = (
            'const w = workspace.activeWindow || workspace.activeClient;\n'
            'callDBus("se.idealvision.viska", "/se/idealvision/viska", '
            '"se.idealvision.viska", "ReportActiveApp", '
            f'{json.dumps(nonce)}, w ? String(w.desktopFileName || w.resourceClass || "") : "");\n'
        )
        path.write_text(script, encoding="utf-8")
        self._pending[nonce] = (request_id, path, name)
        QTimer.singleShot(1500, lambda: self._complete_kwin(nonce, ""))

        def loaded(values: list[Any]) -> None:
            if nonce not in self._pending:
                return
            try:
                script_id = int(values[0])
            except (IndexError, TypeError, ValueError):
                self._complete_kwin(nonce, "")
                return
            if script_id <= 0:
                self._complete_kwin(nonce, "")
                return

            def run_fallback(reply: list[Any]) -> None:
                if reply is None and nonce in self._pending:
                    self._dbus_call(f"/{script_id}", "org.kde.kwin.Script", "run", [],
                                    lambda _reply: None)

            self._dbus_call(f"/Scripting/Script{script_id}", "org.kde.kwin.Script",
                            "run", [], run_fallback)

        self._dbus_call("/Scripting", "org.kde.kwin.Scripting", "loadScript",
                        [str(path), name], loaded)

    def report_active_app(self, nonce: str, app_id: str) -> None:
        if nonce in self._pending:
            self._complete_kwin(nonce, app_id)

    def _complete_kwin(self, nonce: str, app_id: str) -> None:
        pending = self._pending.pop(nonce, None)
        if pending is None:
            return
        request_id, path, name = pending
        with contextlib.suppress(Exception):
            self._dbus_call("/Scripting", "org.kde.kwin.Scripting", "unloadScript",
                            [name], lambda _reply: None)
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        self._finish(request_id, app_id)
