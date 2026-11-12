"""Single-instance guard and local verb channel.

The first instance listens on a per-user QLocalServer socket; any later
launch connects, sends a one-line verb ("focus" for plain relaunch) and
exits. The CLI reuses this channel when the D-Bus session bus is
unavailable, so verbs work even where D-Bus does not.
"""

from __future__ import annotations

import getpass
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from viska import APP_ID

_TIMEOUT_MS = 500


def default_socket_name() -> str:
    # Per-user so two desktop sessions on one machine do not collide.
    return f"{APP_ID}-{getpass.getuser()}"


class SingleInstance(QObject):
    """Primary instance owns the socket and emits verbs sent by later launches."""

    verbReceived = Signal(str)
    status_provider: Callable[[], str] | None = None

    def __init__(self, socket_name: str | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = socket_name or default_socket_name()
        self._server: QLocalServer | None = None

    @property
    def is_primary(self) -> bool:
        return self._server is not None

    def acquire(self) -> bool:
        """Try to become the primary instance; False means one is already running."""
        probe = QLocalSocket()
        probe.connectToServer(self._name)
        if probe.waitForConnected(_TIMEOUT_MS):
            probe.disconnectFromServer()
            return False
        # No live server answered, so any socket file is a leftover from a crash.
        QLocalServer.removeServer(self._name)
        server = QLocalServer(self)
        if not server.listen(self._name):
            return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def send(self, verb: str) -> bool:
        """Send a verb to the primary instance; False if none is reachable."""
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(_TIMEOUT_MS):
            return False
        socket.write(f"{verb}\n".encode())
        delivered = socket.waitForBytesWritten(_TIMEOUT_MS)
        socket.disconnectFromServer()
        return delivered

    def request_status(self) -> str | None:
        """Ask the running instance for its JSON status on the same socket."""
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(_TIMEOUT_MS):
            return None
        socket.write(b"status\n")
        if not socket.waitForBytesWritten(_TIMEOUT_MS):
            return None
        if not socket.canReadLine() and not socket.waitForReadyRead(_TIMEOUT_MS):
            return None
        result = bytes(socket.readLine().data()).decode("utf-8", errors="replace").strip()
        socket.disconnectFromServer()
        return result or None

    def release(self) -> None:
        if self._server is None:
            return
        self._server.close()
        QLocalServer.removeServer(self._name)
        self._server = None

    def _on_new_connection(self) -> None:
        assert self._server is not None
        while (conn := self._server.nextPendingConnection()) is not None:
            conn.readyRead.connect(lambda c=conn: self._drain(c))
            self._drain(conn)

    def _drain(self, conn: QLocalSocket) -> None:
        while conn.canReadLine():
            verb = bytes(conn.readLine().data()).decode().strip()
            if verb == "status":
                response = self.status_provider() if self.status_provider else "{}"
                conn.write((response + "\n").encode("utf-8"))
                conn.flush()
            elif verb:
                self.verbReceived.emit(verb)
