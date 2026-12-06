"""Strict task manifests supplied through the trusted operator boundary."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

FULL_OID = re.compile(r"[0-9a-f]{40}")
_ROW = re.compile(r"- \[(required|optional)\] ([A-Z][A-Z0-9_-]{0,31})@([1-9][0-9]{0,8}): (.+)")
_REVISION = re.compile(r"Revision: ([1-9][0-9]{0,8})")
_MARKER = re.compile(r"- ([A-Z][A-Z0-9_-]{0,31})@([1-9][0-9]{0,8})")


class ManifestError(ValueError):
    """Invalid or conflicting manifest metadata."""


@dataclass(frozen=True)
class WorkflowTask:
    task_id: str
    revision: int
    required: bool
    criteria: str


@dataclass(frozen=True)
class TaskSelection:
    task_id: str
    manifest_revision: int


@dataclass(frozen=True)
class TaskEvidence:
    manifest_revision: int
    manifest_digest: str
    task_id: str
    task_revision: int
    commit_oid: str
    profile: str


@dataclass(frozen=True)
class TaskManifest:
    revision: int
    baseline: str
    tasks: tuple[WorkflowTask, ...]

    @property
    def digest(self) -> str:
        rows = [(task.task_id, task.revision, task.required, task.criteria)
                for task in sorted(self.tasks, key=lambda item: item.task_id)]
        canonical = json.dumps([self.revision, self.baseline, rows], separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def parse_manifest(markdown: str) -> TaskManifest:
    """Read a revision, baseline and explicit required/optional scope."""
    lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    if len(lines) < 4 or lines[0] != "# Task Manifest":
        raise ManifestError("invalid task manifest header")
    revision = _REVISION.fullmatch(lines[1])
    baseline = lines[2].removeprefix("Baseline: ")
    if revision is None or not lines[2].startswith("Baseline: ") or not FULL_OID.fullmatch(baseline):
        raise ManifestError("invalid manifest revision or baseline")

    tasks: dict[str, WorkflowTask] = {}
    if lines[3:] != ["Scope: empty"]:
        for line in lines[3:]:
            match = _ROW.fullmatch(line)
            if match is None:
                raise ManifestError("manifest tasks require scope, stable ID, revision and criteria")
            scope, task_id, task_revision, criteria = match.groups()
            if task_id in tasks:
                raise ManifestError("duplicate manifest task ID")
            tasks[task_id] = WorkflowTask(task_id, int(task_revision), scope == "required", criteria)
    return TaskManifest(int(revision[1]), baseline, tuple(tasks[key] for key in sorted(tasks)))


def parse_markers(markdown: str) -> frozenset[tuple[str, int]]:
    lines = [line.strip() for line in markdown.splitlines() if line.strip()]
    if not lines or lines[0] != "# Task Completions":
        raise ManifestError("invalid completion marker file")
    markers = set()
    for line in lines[1:]:
        match = _MARKER.fullmatch(line)
        if match is None:
            raise ManifestError("invalid completion marker")
        marker = (match[1], int(match[2]))
        if marker in markers:
            raise ManifestError("duplicate completion marker")
        markers.add(marker)
    return frozenset(markers)
