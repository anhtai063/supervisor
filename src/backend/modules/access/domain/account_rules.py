"""Validation rules for management accounts."""
from __future__ import annotations

import re

_USERNAME = re.compile(r"[a-z][a-z0-9._-]{2,63}")
MIN_PASSWORD, MAX_PASSWORD = 12, 256
ROLES = ("admin", "viewer")


class AccountError(ValueError):
    """A rejected account operation; the message is safe to show to an administrator."""


def normalize_username(username) -> str:
    name = username.strip().lower() if isinstance(username, str) else ""
    if not _USERNAME.fullmatch(name):
        raise AccountError("username must be 3-64 characters: lowercase letters, digits, . _ -, starting with a letter")
    return name


def validate_password(password, username: str = "") -> str:
    if not isinstance(password, str) or "\0" in password:
        raise AccountError("invalid password")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"password must be {MIN_PASSWORD}-{MAX_PASSWORD} characters")
    if username and username in password.lower():
        raise AccountError("password must not contain the username")
    if len(set(password)) < 5:
        raise AccountError("password is too repetitive")
    return password
