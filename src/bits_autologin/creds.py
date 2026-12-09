"""Password storage in the OS keychain only (Windows Credential Manager / macOS Keychain)."""
from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "bits-autologin"


def set_password(username: str, password: str) -> None:
    keyring.set_password(SERVICE, username, password)


def get_password(username: str) -> str | None:
    return keyring.get_password(SERVICE, username)


def delete_password(username: str) -> bool:
    try:
        keyring.delete_password(SERVICE, username)
        return True
    except PasswordDeleteError:
        return False
