from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ProjectRegistration:
    id: UUID
    key: str
    name: str
    description: str
    git_remote: str
    git_branch: str


@dataclass(frozen=True, slots=True)
class ReviewBranch:
    name: str
    revision: int


@dataclass(frozen=True, slots=True)
class ReleasePolicy:
    review_branch: str
    main_branch: str
    mode: str
    auto_merge: bool
    revision: int
