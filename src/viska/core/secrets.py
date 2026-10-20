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


def ensure_host_token() -> str | None:
    """The existing host token, or a newly generated one. None without any keyring."""
    token = get_host_token()
    if token is not None:
        return token
    from viska.core.keyring_guard import last_failure_reason

    if last_failure_reason(HOST_TOKEN_ACCOUNT) in ("keyring_locked", "keyring_timeout"):
        return None
    return rotate_host_token()
# The Viska host token (remote GPU client mode) is one more keyring entry.
REMOTE_HOST_ACCOUNT = "viska-remote-host"


def get_remote_host_token() -> str | None:
    return get_key(REMOTE_HOST_ACCOUNT)


def set_remote_host_token(token: str) -> bool:
    return set_key(REMOTE_HOST_ACCOUNT, token)


def delete_remote_host_token() -> bool:
    return delete_key(REMOTE_HOST_ACCOUNT)
