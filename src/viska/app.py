"""Application bootstrap: single instance, QML window, system tray."""

from __future__ import annotations

import dataclasses
import gc
import json
import logging
import sys
from pathlib import Path
from typing import cast

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QUrl
from PySide6.QtGui import QGuiApplication, QIcon, QScreen
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from viska import APP_ID, __version__
from viska.core import secrets
from viska.core.cloudproviders import CloudProvidersController
from viska.core.delivery import FinalizationPipeline
from viska.core.diagnostics import DiagnosticsController
from viska.core.dictation import DictationService
from viska.core.engines.manager import EngineManager
from viska.core.history import HistoryController, HistoryStore
from viska.core.hotkeys.manager import HotkeyManager
from viska.core.hotkeys.shortcut_capture import ShortcutCapture
from viska.core.i18n import TranslationManager
from viska.core.inject import modifier_guard
from viska.core.inject.backends import default_ladder_backends, set_clipboard
from viska.core.inject.base import InjectionLadder
from viska.core.inject.router import DeliveryContext, OutputRouter
from viska.core.ipc import SingleInstance
from viska.core.meeting import MeetingService
from viska.core.mictest import MicTester
from viska.core.models.controller import ModelsController
from viska.core.models.downloader import DownloadManager
from viska.core.models.registry import models_dir
from viska.core.onboarding import OnboardingController
from viska.core.proofread.controller import ProofreadController
from viska.core.recent_segments import RecentSegmentsController
from viska.core.remotehost import RemoteHostController
from viska.core.settings import SettingsService
from viska.core.state import AppController, AppState
from viska.core.statusfile import remove_status, write_status
from viska.core.theme import ThemeController
from viska.core.usage.controller import UsageController
from viska.core.usage.tracker import UsageTracker
from viska.core.window_geometry import WindowGeometry
from viska.host.controller import HostController
from viska.host.local_service import LocalHostDetector
from viska.host.setup import HostSetupController
from viska.tray import TrayIcon, make_tray_icon

MAIN_QML = Path(__file__).parent / "ui" / "Main.qml"
APP_ICON = Path(__file__).parent / "data" / "icons" / "viska.png"


def _monitor_macos_displays(app: QApplication) -> None:
    """Correlate reported blackouts with display changes, without altering modes."""
    if sys.platform != "darwin":
        return
    display_log = logging.getLogger("viska.display")

    def report(event: str, screen: QScreen) -> None:
        geometry = screen.geometry()
        display_log.info(
            "display_event=%s screens=%d width=%d height=%d refresh_hz=%.2f",
            event, len(app.screens()), geometry.width(), geometry.height(),
            screen.refreshRate(),
        )

    def watch(screen: QScreen, event: str = "added") -> None:
        report(event, screen)
        screen.geometryChanged.connect(lambda _rect: report("geometry", screen))
        screen.refreshRateChanged.connect(lambda _rate: report("refresh", screen))

    for screen in app.screens():
        watch(screen, "startup")
    app.screenAdded.connect(watch)
    app.screenRemoved.connect(lambda screen: report("removed", screen))


class ViskaShell:
    """Wires the controller, QML window and tray onto an existing QApplication."""

    def __init__(
        self,
        app: QApplication,
        *,
        settings: SettingsService | None = None,
        with_tray: bool = True,
        start_hotkeys: bool = True,
        data_dir: Path | None = None,
    ) -> None:
        self._app = app
        self._shutdown_started = False
        self.tray: TrayIcon | None = None
        try:
            self._initialize(settings, with_tray, start_hotkeys, data_dir)
        except Exception:
            self._teardown_partial()
            raise

    def _initialize(
        self, settings: SettingsService | None, with_tray: bool,
        start_hotkeys: bool, data_dir: Path | None,
    ) -> None:
        self.settings = settings or SettingsService(parent=self._app)
        app = self._app
        # Install the translator before any QML loads or tray strings render.
        self.translations = TranslationManager(self.settings, app, parent=app)
        self.controller = AppController(parent=app)
        self.controller.stateChanged.connect(self._updateStatusFile)
        self.settings.activeLanguageChanged.connect(self._updateStatusFile)
        self._updateStatusFile()
        self.theme = ThemeController(self.settings, parent=app)
        self.engine = QQmlApplicationEngine(parent=app)
        self.micTester = MicTester(parent=app)
        usage_path = data_dir / "usage.db" if data_dir is not None else None
        self.usage_tracker = UsageTracker(usage_path)
        self.engines = EngineManager()
        self.dictation = DictationService(
            self.controller,
            self.settings,
            tracker=self.usage_tracker,
            parent=app,
            engines=self.engines,
        )
        self.meeting = MeetingService(self.settings, self.engines, self.dictation, parent=app)
        self.dictation.notifier = self._notify
        # Host mode shares the engines above; it follows the host_enabled setting.
        self.host = HostController(self.settings, self.engines, parent=app,
                                   restart_service_on_lan_change=True)
        # While a background host service of this machine is healthy, the GUI's own
        # (local) dictation uses it instead of loading a second model copy.
        self.dictation.local_host = LocalHostDetector(
            self.settings.host_port_value,
            secrets.get_host_token,
            in_app_running=lambda: bool(self.host.running),
        )
        self.downloads = DownloadManager(
            models_dir(self.settings.models_dir_value()), parent=app
        )
        self.onboarding = OnboardingController(
            self.settings,
            downloads=self.downloads,
            ui_language=self.translations.current,
            parent=app,
        )
        self.models = ModelsController(
            self.settings, self.downloads,
            ui_language=self.translations.current, parent=app, engines=self.engines,
        )
        from viska.core.languages import LanguageController

        self.languages = LanguageController(self.settings, self.controller, parent=app)
        self.meeting.set_languages(self.languages)
        self.dictation.set_languages(self.languages)
        self.models.rowsChanged.connect(self.languages.refresh)
        self.downloads.downloadFinished.connect(lambda _id: self.languages.refresh())
        self.hotkeys = HotkeyManager(self.settings, parent=app)
        self.hotkeys.toggleRequested.connect(self.dictation.toggle)
        self.hotkeys.toggleAltRequested.connect(self.dictation.toggleAlternate)
        self.hotkeys.translateRequested.connect(self.dictation.toggleTranslate)
        self.hotkeys.commandRequested.connect(self.dictation.toggleCommand)
        self.hotkeys.languageRequested.connect(self.languages.cycle)
        self.hotkeys.pttPressed.connect(self.dictation.startListening)
        self.hotkeys.pttReleased.connect(self.dictation.stopListening)
        if start_hotkeys and self.settings.hotkeys_enabled_value():
            self.hotkeys.start()  # statuses surface in the UI either way
        # Any hotkey config change in Settings → re-run the ladder.
        self.settings.evdevEnabledChanged.connect(lambda _on: self.hotkeys.restart())
        self.settings.evdevModifierChanged.connect(lambda _m: self.hotkeys.restart())
        self.settings.hotkeyToggleChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.hotkeyToggleAltChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.hotkeyTranslateChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.hotkeyCommandChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.hotkeyPttChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.hotkeyLanguageChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.macosDoubleTapEnabledChanged.connect(lambda _on: self.hotkeys.restart())
        self.settings.macosFallbackHotkeyChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.macosAltHotkeyChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.macosLanguageHotkeyChanged.connect(lambda _c: self.hotkeys.restart())
        self.settings.windowsDoubleTapEnabledChanged.connect(lambda _on: self.hotkeys.restart())
        self.settings.hotkeysEnabledChanged.connect(
            lambda on: self.hotkeys.restart() if on else self.hotkeys.stop()
        )

        # Reading modifier state before typing uses the same consent as evdev hotkeys.
        modifier_guard.set_consented(self.settings.evdev_enabled_value())
        self.settings.evdevEnabledChanged.connect(modifier_guard.set_consented)
        self.injection = InjectionLadder(
            default_ladder_backends(self._notify, settings=self.settings), parent=app
        )
        self.injection.probe_all()
        self.injection.resume_portal_if_saved()
        self.router = OutputRouter(self.settings, self.injection, self._notify, parent=app)
        self.router.own_window_active = self._windowIsActive
        self._delivery_contexts: list[DeliveryContext] = []
        self.dictation.preparingDelivery.connect(self._captureDeliveryContext)
        # A failed/empty recording must not leave its captured native target
        # around for a later import or recording.
        self.dictation.deliveryAborted.connect(self._discardLatestDeliveryContext)
        # A model downloaded in the wizard becomes selectable immediately.
        self.onboarding.stateChanged.connect(
            lambda _state: self.dictation.refreshModelStatus()
        )
        context = self.engine.rootContext()
        context.setContextProperty("languageController", self.languages)
        context.setContextProperty("appController", self.controller)
        context.setContextProperty("settingsService", self.settings)
        context.setContextProperty("theme", self.theme)
        context.setContextProperty("micTester", self.micTester)
        context.setContextProperty("dictationService", self.dictation)
        context.setContextProperty("meetingService", self.meeting)
        context.setContextProperty("onboarding", self.onboarding)
        context.setContextProperty("modelsController", self.models)
        context.setContextProperty("hotkeyManager", self.hotkeys)
        context.setContextProperty("injectionLadder", self.injection)
        context.setContextProperty("outputRouter", self.router)
        context.setContextProperty("hostController", self.host)
        self.hostSetup = HostSetupController(
            self.settings, models=self.models, host=self.host, parent=app
        )
        context.setContextProperty("hostSetup", self.hostSetup)
        self.windowGeometry = WindowGeometry(parent=app)
        context.setContextProperty("windowGeometry", self.windowGeometry)
        from viska.core.log import log_file_path

        self.diagnostics = DiagnosticsController(self.dictation.diagnostics_status, parent=app)
        context.setContextProperty("diagnosticsController", self.diagnostics)
        self.cloud = CloudProvidersController(parent=app)
        context.setContextProperty("cloudProviders", self.cloud)
        self.remoteHost = RemoteHostController(self.settings, parent=app)
        self.languages.set_remote(self.remoteHost)
        self.remoteHost.hasTokenChanged.connect(self.dictation.remote_host_changed)
        self.dictation.noticeOccurred.connect(self._notify)
        context.setContextProperty("remoteHostController", self.remoteHost)
        self.usage = UsageController(self.settings, self.usage_tracker, parent=app)
        context.setContextProperty("usageController", self.usage)
        self.proofread = ProofreadController(
            self.settings,
            tracker=self.usage_tracker,
            ui_language=self.translations.current,
            parent=app,
        )
        context.setContextProperty("proofreadController", self.proofread)
        self.dictation.set_app_prompt_language(self.proofread._prompt_language)
        self.finalization = FinalizationPipeline(self.settings, self.proofread, parent=app)
        self.dictation.finalTextForDelivery.connect(self._finalizeDictationText)
        self.finalization.finalTextWithContext.connect(self._deliverFinalText)
        context.setContextProperty("finalizationPipeline", self.finalization)
        # Confirm blind language toggles (tray/shortcut) when the window is hidden.
        self.settings.activeLanguageChanged.connect(self._onLanguageSwitched)
        history_store = HistoryStore(data_dir / "history.db") if data_dir is not None else None
        self.history = HistoryController(self.settings, store=history_store, parent=app)
        self.recentSegments = RecentSegmentsController(self.settings, parent=app)
        self.finalization.finalTextWithOriginal.connect(
            lambda text, original: self.history.record(
                text, self.dictation._get_model_name(), original
            )
        )
        self.finalization.originalRestoreRequested.connect(self._restoreOriginalText)
        self.finalization.finalText.connect(
            lambda text: self.recentSegments.record(text, self.dictation._get_model_name())
        )
        self.finalization.finalTextWithContext.connect(
            lambda text, _context: self._onFinalText(text)
        )
        context.setContextProperty("historyController", self.history)
        self.shortcutCapture = ShortcutCapture(parent=app)
        # A chord that is already bound must not start dictation while it is re-recorded.
        self.shortcutCapture.listeningChanged.connect(self.hotkeys.set_muted)
        context.setContextProperty("shortcutCapture", self.shortcutCapture)
        context.setContextProperty("recentSegmentsController", self.recentSegments)
        context.setContextProperty("appVersion", __version__)
        context.setContextProperty("appLogPath", str(log_file_path()))
        self.engine.load(QUrl.fromLocalFile(str(MAIN_QML)))
        if not self.engine.rootObjects():
            raise RuntimeError(f"failed to load {MAIN_QML}")

        # Some Linux panels show the window icon but no notification area.
        if sys.platform == "linux":
            self.controller.stateChanged.connect(self._updateWindowIcon)
        if with_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = TrayIcon(
                self.controller, actions=self.dictation, settings=self.settings,
                languages=self.languages,
                parent=app,
            )
            self.tray.showWindowRequested.connect(self.focusWindow)
            self.tray.quitRequested.connect(app.quit)
            self.tray.show()
        # With a tray the window closes to the tray; without one, closing quits.
        app.setQuitOnLastWindowClosed(self.tray is None)
        self.translations.languageChanged.connect(self._onLanguageChanged)

        self.dbus: object | None = None
        self.dbus_status: object | None = None
        if sys.platform != "win32":
            # QtDBus is optional in PySide's Windows wheels. The local socket
            # channel remains the cross-platform single-instance control path.
            from viska.dbusapi import ViskaDBusService, register_dbus

            self.dbus = ViskaDBusService(
                self.controller,
                actions=self.dictation,
                show_settings=self.focusWindow,
                status_provider=self.statusJson,
                app_probe=self.dictation.app_probe,
                parent=app,
            )
            self.dbus_status = register_dbus(self.dbus)
            if not self.dbus_status.available:
                # Not fatal: CLI verbs fall back to the local socket channel.
                print(
                    f"viska: D-Bus service unavailable: {self.dbus_status.detail}", file=sys.stderr
                )
        self.host.apply()  # starts the server when host_enabled; failures land in lastError
        self.dictation.local_host.cached()  # start the first background service check
        app.aboutToQuit.connect(self.shutdown)

    def _updateWindowIcon(self) -> None:
        window = self.window
        if window is not None:
            window.setIcon(make_tray_icon(AppState.LISTENING)
                           if self.controller.app_state is AppState.LISTENING
                           else QIcon(str(APP_ICON)))

    def _onLanguageChanged(self, code: str = "") -> None:
        # Model descriptions come from the catalog, not from Qt translations:
        # the list must be told which language to show (en/sv; others use en).
        self.models.setUiLanguage(code or self.translations.current)
        self.engine.retranslate()
        if self.tray is not None:
            self.tray.retranslate()

    def _windowIsActive(self) -> bool:
        window = self.window
        return window is not None and window.isActive()

    def _notify(self, title: str, body: str) -> None:
        window = self.window
        if window is not None and window.isActive():
            return  # the user is looking at the app already
        if self.tray is not None:
            self.tray.showMessage(title, body)

    def _onLanguageSwitched(self, code: str) -> None:
        from viska.tray import LANGUAGE_NAMES

        if not self.settings.notifications_enabled_value():
            return
        name = LANGUAGE_NAMES.get(code, code.upper())
        self._notify(
            QCoreApplication.translate("Shell", "Dictation language"), name
        )

    def _onFinalText(self, text: str) -> None:
        if not self.settings.notifications_enabled_value() or self.router.fallbackNotified:
            return
        preview = text if len(text) <= 80 else text[:77] + "…"
        self._notify(QCoreApplication.translate("DictationService", "Transcription ready"), preview)

    def _captureDeliveryContext(self) -> None:
        context = self.router.captureExternalTarget()
        context = dataclasses.replace(
            context, proofread_override=self.dictation.proofread_override_for_recording(),
            translate=self.dictation.translate_for_recording(),
            command_selection=self.dictation.command_for_recording(),
            app_id=self.dictation.app_for_recording(),
        )
        self._delivery_contexts.append(context)

    def _discardLatestDeliveryContext(self, was_live_recording: bool) -> None:
        if was_live_recording and self._delivery_contexts:
            self._delivery_contexts.pop()
        self.router.clearDeliveryContext()

    def _finalizeDictationText(self, text: str, was_live_recording: bool,
                               skip_local_proofread: bool = False,
                               command_language: str = "") -> None:
        if self._shutdown_started:
            return
        # Imports have no captured external target and must be delivered to
        # Viska, even if the user changes application while a long file runs.
        context = (
            self._delivery_contexts.pop(0)
            if was_live_recording and self._delivery_contexts
            else DeliveryContext(external=False)
        )
        self.finalization.finalize(
            text, context, proofread=getattr(context, "proofread_override", None),
            skip_local_proofread=skip_local_proofread,
            translate=getattr(context, "translate", False),
            language=command_language,
        )

    def _restoreOriginalText(self, text: str) -> None:
        """Show the pre-proofreading text in Viska's editor and copy it.

        Uses the router's editor path (the one a delivery to Viska's own window takes) and
        the clipboard mechanism behind Copy; it never types into another application."""
        if self._shutdown_started or not text:
            return
        self.router.editorReady.emit(text)
        set_clipboard(text)

    def _deliverFinalText(self, text: str, context: object) -> None:
        if self._shutdown_started:
            # Text that was still being proofread when Viska quit: the clipboard
            # is the only place left where it is not lost.
            if text:
                clipboard = QGuiApplication.clipboard()
                if clipboard is not None:
                    clipboard.setText(text)
            return
        delivery_context = context if isinstance(context, DeliveryContext) else None
        external = (
            delivery_context.external
            if delivery_context is not None
            else not self._windowIsActive()
        )
        # The external router owns clipboard publication. A preceding Qt write
        # can compete with its Wayland owner, especially while Viska is hidden.
        router_owns_clipboard = external and self.settings.outputMode != "in_app"
        copied = bool(
            not router_owns_clipboard and cast(bool, self.settings.autoCopy) and set_clipboard(text)
        )
        self.router.deliverFinal(text, clipboard_prepared=copied, context=delivery_context)

    @property
    def window(self) -> QQuickWindow | None:
        if self._shutdown_started:
            return None
        roots = self.engine.rootObjects()
        if not roots:
            return None
        root = roots[0]
        return root if isinstance(root, QQuickWindow) else None

    def focusWindow(self) -> None:
        window = self.window
        if window is None:
            return
        window.show()
        window.raise_()
        window.requestActivate()

    def statusJson(self) -> str:
        return json.dumps({
            "state": self.controller.app_state.value,
            "language": self.settings.active_language_value(),
            "engine": self.settings.engine_value(),
            "version": __version__,
        })

    def _updateStatusFile(self, *_args: object) -> None:
        write_status(self.controller.app_state.value, self.settings.active_language_value())

    def handleVerb(self, verb: str) -> None:
        if verb in ("focus", "settings"):
            # A dedicated settings view arrives with M1; focus the window for now.
            self.focusWindow()
        elif verb == "toggle":
            self.dictation.toggle()
        elif verb == "translate":
            self.dictation.toggleTranslate()
        elif verb == "command":
            self.dictation.toggleCommand()
        elif verb == "start":
            self.dictation.startListening()
        elif verb == "stop":
            self.dictation.stopListening()
        elif verb == "cancel":
            self.dictation.cancel()

    def _teardown_partial(self) -> None:
        """Stop only resources created before a failed shell construction."""
        self._shutdown_started = True
        remove_status()
        for name, method in (
            ("hotkeys", "stop"),
            ("finalization", "shutdown"),
            ("proofread", "shutdown"),
            ("meeting", "shutdown"),
            ("dictation", "shutdown"),
            ("host", "shutdown"),
            ("engines", "shutdown"),
            ("micTester", "stop"),
            ("downloads", "shutdown"),
        ):
            resource = getattr(self, name, None)
            if resource is not None:
                try:
                    getattr(resource, method)()
                except Exception:
                    logging.getLogger("viska").warning("partial teardown failed for %s", name)
        if hasattr(self, "_delivery_contexts"):
            self._delivery_contexts.clear()
        if hasattr(self, "router"):
            try:
                self.router.clearDeliveryContext()
            except Exception:
                logging.getLogger("viska").warning("partial teardown failed for router")
        if hasattr(self, "engine"):
            try:
                self._destroy_qml()
            except Exception:
                logging.getLogger("viska").warning("partial teardown failed for QML")
        if self.tray is not None:
            try:
                self.tray.hide()
                self.tray.deleteLater()
            except Exception:
                logging.getLogger("viska").warning("partial teardown failed for tray")
            self.tray = None
        for name, method in (("history", "close"), ("usage_tracker", "close")):
            resource = getattr(self, name, None)
            if resource is not None:
                try:
                    getattr(resource, method)()
                except Exception:
                    logging.getLogger("viska").warning("partial teardown failed for %s", name)
        try:
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self._app.processEvents()
        except Exception:
            logging.getLogger("viska").warning("partial teardown failed for deferred deletes")

    def shutdown(self) -> None:
        """Release QML and backend resources before QApplication destruction.

        PySide's interpreter-exit cleanup can otherwise destroy the app, QML
        root and context objects in an unsafe order. A field coredump on 0.5.8
        showed QQuickTextInput reacting to QObject destruction while
        QCoreApplication was already being torn down.
        """
        if self._shutdown_started:
            return
        self._shutdown_started = True
        remove_status()
        self.hotkeys.stop()
        # Invalidate queued work before deleting QML or closing its stores.
        self.finalization.shutdown()
        self.proofread.shutdown()
        self.meeting.shutdown()
        self.dictation.shutdown()
        self.host.shutdown()
        self.engines.shutdown()
        self.micTester.stop()
        self.downloads.shutdown()
        self._delivery_contexts.clear()
        self.router.clearDeliveryContext()
        self._destroy_qml()
        if self.tray is not None:
            self.tray.hide()
            self.tray.deleteLater()
            self.tray = None
        self.history.close()
        self.usage_tracker.close()

    def _destroy_qml(self) -> None:
        for root in list(self.engine.rootObjects()):
            if isinstance(root, QQuickWindow):
                root.hide()
                root.close()
            root.deleteLater()
        self.engine.clearSingletons()
        self.engine.clearComponentCache()
        self.engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self._app.processEvents()


def windows_qpa_platform(current: str | None, platform: str = sys.platform) -> str | None:
    """Return the QT_QPA_PLATFORM value that disables native menus on Windows.

    Qt 6.11.2's native Windows tray-menu conversion can alias a submenu with the
    root menu, so the recursive item lookup overflows the stack (c00000fd in
    qwindows.dll) as soon as the tray menu with submenus is populated. Widget
    menus avoid it. Returns None when the value should be left untouched.
    """
    if platform != "win32":
        return None
    if not current:
        return "windows:menus=none"
    name, sep, options = current.partition(":")
    if name != "windows" or "menus=" in options:
        return None
    return f"{current},menus=none" if sep and options else f"{name}:menus=none"


def main(argv: list[str] | None = None, *, log_path: Path | None = None) -> int:
    import os

    from viska.core.startup import initialize_logging, show_startup_error

    if log_path is None:
        log_path = initialize_logging()

    # Fusion ships with Qt, looks far better than Basic and respects our
    # palette. (org.kde.desktop cannot load into the PyPI PySide6 build —
    # different Qt binary than the distro's — so it is not attempted.)
    if not os.environ.get("QT_QUICK_CONTROLS_STYLE"):
        from PySide6.QtQuickControls2 import QQuickStyle

        QQuickStyle.setStyle("Fusion")

    qpa = windows_qpa_platform(os.environ.get("QT_QPA_PLATFORM"))
    if qpa is not None:
        os.environ["QT_QPA_PLATFORM"] = qpa

    args = sys.argv if argv is None else [sys.argv[0], *argv]
    app = QApplication(args)
    _monitor_macos_displays(app)
    app.setApplicationName("viska")
    app.setApplicationDisplayName("Viska")
    app.setApplicationVersion(__version__)
    app.setOrganizationDomain("idealvision.se")
    app.setDesktopFileName(APP_ID)
    if APP_ICON.exists():
        app.setWindowIcon(QIcon(str(APP_ICON)))
    # One point up across the board — the default reads too small on
    # Linux desktops (field feedback: "too tiny UI").
    font = app.font()
    font.setPointSize(font.pointSize() + 1)
    app.setFont(font)

    # Open-fd watchdog (Linux): the 0.5.6 field crash was fd exhaustion
    # (evdev rescan leak) surfacing as "QWaylandMimeData: pipe2() failed"
    # then an EGL abort. Log the count so a regression is visible in the
    # log long before the crash.
    fd_timer: QTimer | None = None
    if sys.platform == "linux":
        fd_log = logging.getLogger("viska.fds")

        def _log_fd_count() -> None:
            try:
                count = len(os.listdir("/proc/self/fd"))
            except OSError:
                return
            level = logging.WARNING if count > 512 else logging.INFO
            fd_log.log(level, "open file descriptors: %d", count)

        fd_timer = QTimer(parent=app)
        fd_timer.setInterval(60_000)
        fd_timer.timeout.connect(_log_fd_count)
        fd_timer.start()

    guard = SingleInstance(parent=app)
    if not guard.acquire():
        # Another instance is running: ask it to come to the front instead.
        guard.send("focus")
        del guard, app
        gc.collect()
        return 0

    try:
        shell = ViskaShell(app)
    except Exception:
        logging.getLogger("viska").exception("startup failed")
        show_startup_error(log_path)
        guard.release()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        del guard, app
        gc.collect()
        return 1
    guard.verbReceived.connect(shell.handleVerb)
    guard.status_provider = shell.statusJson
    app.aboutToQuit.connect(guard.release)
    code = app.exec()
    shell.shutdown()

    # Tear the application down while Python and Qt are still alive, rather
    # than relying on interpreter-exit cleanup for the QApplication.
    del shell, guard, app
    gc.collect()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
