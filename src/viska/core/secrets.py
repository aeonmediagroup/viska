"""API keys live in the system keyring only (decision D6).

KWallet on Plasma, Secret Service elsewhere, Keychain on macOS — all via
the `keyring` package. The settings JSON never holds a key; neither do
logs. Every failure degrades to "no key" plus a reason for the UI.
"""

from __future__ import annotations

import os
from secrets import token_urlsafe

import keyring
import keyring.errors

SERVICE = "se.idealvision.viska"


def keyring_available() -> tuple[bool, str]:
    try:
        backend = keyring.get_keyring()
        name = type(backend).__name__
        if "fail" in name.lower() or "null" in name.lower():
            return False, f"no usable keyring backend ({name})"
        return True, name
    except Exception as exc:
        return False, str(exc)


def get_key(provider: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, provider)
    except Exception:
        return None


def set_key(provider: str, key: str) -> bool:
    try:
        keyring.set_password(SERVICE, provider, key)
        from viska.core.keyring_guard import invalidate

        invalidate(provider)
        return True
    except Exception:
        return False


def delete_key(provider: str) -> bool:
    try:
        keyring.delete_password(SERVICE, provider)
        from viska.core.keyring_guard import invalidate

        invalidate(provider)
        return True
    except keyring.errors.PasswordDeleteError:
        return False
    except Exception:
        return False


def get_key_guarded(provider: str) -> str | None:
    from viska.core.keyring_guard import guarded_get_key

    return guarded_get_key(provider)


# -- host-mode bearer token (docs/ARCHITECTURE.md D14) -----------------------

HOST_TOKEN_ACCOUNT = "viska-host"
HOST_TOKEN_ENV = "VISKA_HOST_TOKEN"


def get_host_token() -> str | None:
    """The host bearer token: ``VISKA_HOST_TOKEN`` wins, else the keyring entry.

    The environment override exists for headless and service use, where a
    systemd user service may not reach the Secret Service.
    """
    override = os.environ.get(HOST_TOKEN_ENV, "").strip()
    if override:
        return override
    return get_key_guarded(HOST_TOKEN_ACCOUNT) or None


def rotate_host_token() -> str | None:
    """Generate a fresh token and store it in the keyring; None if that fails.

    The value is read back: a null keyring backend accepts writes and forgets
    them, which would silently issue a new token on every start.
    """
    token = token_urlsafe(32)
    if not set_key(HOST_TOKEN_ACCOUNT, token):
        return None
    return token if get_key(HOST_TOKEN_ACCOUNT) == token else None


def host_token_status() -> tuple[str | None, str | None]:
    """Return the token and read failure; (None, None) means explicitly absent."""
    override = os.environ.get(HOST_TOKEN_ENV, "").strip()
    if override:
        return override, None
    from viska.core.keyring_guard import last_failure_reason

    token = get_key_guarded(HOST_TOKEN_ACCOUNT)
    return token, last_failure_reason(HOST_TOKEN_ACCOUNT)


def ensure_host_token() -> str | None:
    """Create a token only after a successful keyring read found no entry."""
    token, failure = host_token_status()
    if token is not None or failure is not None:
        return token
    return rotate_host_token()


# The legacy account is migrated to a per-address entry on first access.
REMOTE_HOST_ACCOUNT = "viska-remote-host"


def _remote_account(url: str, pin: str | None = None) -> str | None:
    """Keyring account of a remote host's token.

    A pinned host (local network, docs/HOST_PROTOCOL.md) is identified by its pin, so the
    token survives a new address: ``viska-remote-host:pin:<pin>``. Without a pin the
    account is per address. A pin that is not valid gives no account.
    """
    if pin:
        from viska.host.tls import parse_pin

        return f"{REMOTE_HOST_ACCOUNT}:pin:{pin}" if parse_pin(pin) is not None else None
    from viska.core.settings import normalize_remote_host_url

    normalized = normalize_remote_host_url(url)
    return f"{REMOTE_HOST_ACCOUNT}:{normalized}" if normalized else None


def get_remote_host_token(url: str, pin: str | None = None) -> str | None:
    account = _remote_account(url, pin)
    if account is None:
        return None
    token = get_key_guarded(account)
    if token is not None or pin:
        return token
    from viska.core.keyring_guard import last_failure_reason

    if last_failure_reason(account) in ("keyring_locked", "keyring_timeout"):
        return None
    legacy = get_key_guarded(REMOTE_HOST_ACCOUNT)
    if legacy is None:
        return None
    if set_key(account, legacy):
        delete_key(REMOTE_HOST_ACCOUNT)
    return legacy


def set_remote_host_token(url: str, token: str, pin: str | None = None) -> bool:
    account = _remote_account(url, pin)
    return bool(account and set_key(account, token))


def delete_remote_host_token(url: str, pin: str | None = None) -> bool:
    account = _remote_account(url, pin)
    return bool(account and delete_key(account))
