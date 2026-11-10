"""One-at-a-time, bounded keyring reads without an unlock prompt."""

from __future__ import annotations

import logging
import sys
import threading
import time

import keyring

SERVICE = "se.idealvision.viska"

log = logging.getLogger("viska.host")
_lock = threading.Lock()
_turn = threading.Condition(_lock)
_in_flight = False
_healthy_until = 0.0
_cache: dict[str, str] = {}
_failures: dict[str, str | None] = {}
_warned: dict[str, float] = {}
_versions: dict[str, int] = {}


def invalidate(account: str) -> None:
    with _lock:
        _versions[account] = _versions.get(account, 0) + 1
        _cache.pop(account, None)
        _failures.pop(account, None)


def last_failure_reason(account: str) -> str | None:
    with _lock:
        return _failures.get(account)


def _read(account: str) -> tuple[str | None, str | None]:
    try:
        backend = keyring.get_keyring()
        if (sys.platform.startswith("linux") and
                "secretservice" in type(backend).__module__.lower()):
            import secretstorage

            conn = secretstorage.dbus_init()
            try:
                if secretstorage.get_default_collection(conn).is_locked():
                    return None, "keyring_locked"
            finally:
                conn.close()
        return backend.get_password(SERVICE, account), None
    except Exception:
        return None, "keyring_error"


def guarded_get_key(account: str, deadline: float = 1.5) -> str | None:
    global _in_flight, _healthy_until
    done = threading.Event()
    end = time.monotonic() + deadline
    with _turn:
        # One keyring thread at a time. A healthy read ahead of us finishes in
        # milliseconds, so wait for our turn rather than report a stored key as
        # missing; a read that has already outlived its own deadline is stuck,
        # and then nobody waits behind it.
        while _in_flight:
            if account in _cache:
                return _cache[account]
            remaining = min(end, _healthy_until) - time.monotonic()
            if remaining <= 0 or not _turn.wait(remaining):
                if _in_flight:
                    _failures[account] = "keyring_timeout"
                    return None
        _in_flight = True
        _healthy_until = end
        version = _versions.get(account, 0)

    def work() -> None:
        global _in_flight
        value, reason = _read(account)
        with _turn:
            if value is not None and _versions.get(account, 0) == version:
                _cache[account] = value
            if _versions.get(account, 0) == version:
                _failures[account] = reason
                if value is None:
                    _cache.pop(account, None)
            _in_flight = False
            _turn.notify_all()
        done.set()

    threading.Thread(target=work, daemon=True, name="viska-keyring").start()
    if not done.wait(max(0.0, end - time.monotonic())):
        with _lock:
            if account not in _cache:
                _failures[account] = "keyring_timeout"
            now = time.monotonic()
            warn = now - _warned.get(account, float("-inf")) >= 60
            if warn:
                _warned[account] = now
            cached = _cache.get(account)
        if warn:
            log.warning("keyring_read_timeout account=%s", account)
        return cached
    with _lock:
        return _cache.get(account) if _failures.get(account) is None else None
