"""Detect a Viska host running on this machine (host mode B5). Qt-free.

Two questions, both answered over loopback with ``GET /health``:

* ``probe_host_service``: does *a Viska host of this version* answer on the port?
  The in-app host uses it to avoid a second server on the port of the background
  service.
* ``LocalHostDetector``: can this app's own dictation use that host instead of
  loading a second copy of the model? It also proves that the keyring token is
  accepted (``GET /v1/models``) and caches the answer for ``ttl`` seconds, so a
  dictation never pays for the probe twice in a row.

Neither logs the token, and neither ever sends audio or text.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from viska import __version__

log = logging.getLogger("viska.host")

PROBE_TIMEOUT_S = 1.0
DETECTION_TTL_S = 30.0
HEALTH_APP = "viska"  # the marker our own /health carries


def probe_host_service(port: int, timeout: float = PROBE_TIMEOUT_S) -> dict[str, Any] | None:
    """The ``/health`` JSON when this version of Viska serves ``port`` on loopback."""
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/health", timeout=timeout)
        data = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if (
        response.status_code == 200
        and isinstance(data, dict)
        and data.get("status") == "ok"
        and data.get("version") == __version__
    ):
        return data
    return None


def probe_port_owner(port: int, timeout: float = PROBE_TIMEOUT_S) -> str:
    """Who holds a busy port: ``"legacy_remote"`` for the old standalone Viska Remote
    server (its ``/health`` has a ``model`` key but no ``"app": "viska"`` marker),
    otherwise ``"other"``."""
    try:
        data = httpx.get(f"http://127.0.0.1:{port}/health", timeout=timeout).json()
    except (httpx.HTTPError, ValueError):
        return "other"
    if isinstance(data, dict) and "model" in data and data.get("app") != HEALTH_APP:
        return "legacy_remote"
    return "other"


def check_local_host(port: int, get_token: Callable[[], str | None]) -> bool:
    """A ready host of this version that accepts the token. The keyring is only
    asked once a host answers, so a machine without one never touches it."""
    health = probe_host_service(port)
    if health is None or not health.get("ready", False):
        return False
    token = get_token()
    if not token:
        return False
    nonce = secrets.token_hex(32)
    try:
        challenge = httpx.get(
            f"http://127.0.0.1:{port}/v1/local/proof", params={"nonce": nonce},
            timeout=PROBE_TIMEOUT_S,
        )
        if challenge.status_code != 200:
            return False
        proof = challenge.json().get("proof")
        expected = hmac.new(token.encode(), nonce.encode(), hashlib.sha256).hexdigest()
        if not isinstance(proof, str) or not hmac.compare_digest(proof, expected):
            return False
        response = httpx.get(
            f"http://127.0.0.1:{port}/v1/models",
            headers={"Authorization": f"Bearer {token}"},
            timeout=PROBE_TIMEOUT_S,
        )
    except (httpx.HTTPError, ValueError, AttributeError):
        return False
    return response.status_code == 200


class LocalHostDetector:
    """Cached "is there a usable host service on this machine?" for the GUI."""

    def __init__(
        self,
        port: Callable[[], int],
        token: Callable[[], str | None],
        in_app_running: Callable[[], bool] = lambda: False,
        check: Callable[[int, Callable[[], str | None]], bool] = check_local_host,
        clock: Callable[[], float] = time.monotonic,
        ttl: float = DETECTION_TTL_S,
    ) -> None:
        self._port = port
        self._token = token
        self._in_app_running = in_app_running
        self._check = check
        self._clock = clock
        self._ttl = ttl
        self._lock = threading.Lock()
        self._value: bool | None = None
        self._checked_at = 0.0
        self._refreshing = False

    def _fresh(self) -> bool:
        return self._value is not None and self._clock() - self._checked_at < self._ttl

    def _probe(self) -> bool:
        healthy = bool(self._check(self._port(), self._token))
        with self._lock:
            self._value, self._checked_at = healthy, self._clock()
        return healthy

    def target(self) -> tuple[str, str] | None:
        """(loopback URL, token) of a usable host service, else None. May block ~1 s
        when the cache is stale: call it from a worker thread."""
        if self._in_app_running():  # that server is our own process, not a service
            return None
        with self._lock:
            fresh, value = self._fresh(), self._value
        if not (value if fresh else self._probe()):
            return None
        token = self._token()
        return (f"http://127.0.0.1:{self._port()}", token) if token else None

    def cached(self) -> bool | None:
        """The last answer without blocking (None before the first probe). A stale
        answer starts a refresh in the background."""
        with self._lock:
            value, fresh, refreshing = self._value, self._fresh(), self._refreshing
            if not fresh and not refreshing:
                self._refreshing = True
                start = True
            else:
                start = False
        if start:
            threading.Thread(target=self._refresh, name="viska-local-host", daemon=True).start()
        return value if not self._in_app_running() else False

    def _refresh(self) -> None:
        try:
            self._probe()
        finally:
            with self._lock:
                self._refreshing = False

    def mark_failed(self) -> None:
        """The host failed a real request: treat it as down until the next probe."""
        with self._lock:
            self._value, self._checked_at = False, self._clock()
