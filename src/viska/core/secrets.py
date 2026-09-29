"""API keys live in the system keyring only (decision D6).

KWallet on Plasma, Secret Service elsewhere, Keychain on macOS — all via
the `keyring` package. The settings JSON never holds a key; neither do
logs. Every failure degrades to "no key" plus a reason for the UI.
"""

from __future__ import annotations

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
        return True
    except Exception:
        return False


def delete_key(provider: str) -> bool:
    try:
        keyring.delete_password(SERVICE, provider)
        return True
    except keyring.errors.PasswordDeleteError:
        return False
    except Exception:
        return False


# The Viska host token (remote GPU client mode) is one more keyring entry.
REMOTE_HOST_ACCOUNT = "viska-remote-host"


def get_remote_host_token() -> str | None:
    return get_key(REMOTE_HOST_ACCOUNT)


def set_remote_host_token(token: str) -> bool:
    return set_key(REMOTE_HOST_ACCOUNT, token)


def delete_remote_host_token() -> bool:
    return delete_key(REMOTE_HOST_ACCOUNT)
