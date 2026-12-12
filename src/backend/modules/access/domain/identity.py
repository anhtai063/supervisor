"""Authenticated project identity and digests for high-entropy credentials."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ManagedPrincipal:
    role: Literal["agent", "reviewer"]
    project_id: UUID
    token_digest: bytes


def credential_digest(value: str) -> bytes:
    return sha256(value.encode()).digest()
