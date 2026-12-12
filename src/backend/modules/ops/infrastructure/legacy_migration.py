"""Offline validation and import of the pre-R1 files."""
from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from modules.legacy.history import RULES, SOURCES, STATUSES, VERDICTS, code, count, safe_history, signature
from modules.legacy.storage import (
    DB_NAME, LEGACY_NAMES, StorageError, connect, initialize, publish_new, utc_now,
    validate_contents, validate_schema,
)

_CUTOFF_FORMAT = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)
_HARD_DECISIONS = {
    "stop": ({"skipped"}, "blocked"),
    "self_reported": ({"skipped"}, "blocked"),
    "max_rounds": ({"skipped"}, "blocked"),
    "repeat_error": ({"fail", "error"}, "blocked"),
    "fix_failure": ({"fail", "error"}, "continue"),
    "next_task": ({"pass"}, "continue"),
    "all_done": ({"pass"}, "done"),
}
_EARLY_FALLBACKS = {
    "llm_config", "daily_strong_budget", "invalid_json", "timeout", "http_error", "network_error", "local_io",
}


def _validate_decision(row: dict, line_no: int) -> None:
    rule, verdict, source = row["rule"], row["verdict"], row["source"]
    statuses, hard_verdict = _HARD_DECISIONS[rule]
    reason = row.get("fallback_reason")
    proposed = row.get("llm_verdict")
    overruled = row.get("overruled_by")
    no_override = "llm_verdict" not in row and "overruled_by" not in row
    valid = False
    if source == "hard_rule":
        valid = verdict == hard_verdict and "fallback_reason" not in row and no_override
    elif hard_verdict == "continue" and source == "llm":
        valid = no_override and (
            (verdict in {"continue", "blocked"} and "fallback_reason" not in row)
            or (verdict == "continue" and reason == "irrelevant_or_empty_instruction")
        )
    elif hard_verdict == "continue" and source == "hard_rule_fallback" and verdict == "continue":
        valid = ((code(reason, _EARLY_FALLBACKS) is not None and no_override) or
                 (overruled == rule and ((reason == "rejected_verdict" and proposed == "done")
                  or (reason == "unsafe_instruction" and code(proposed, {"continue", "blocked"}) is not None))))
    if row["verifier"]["status"] not in statuses or not valid:
        raise StorageError(f"legacy_semantic_mismatch: reconcile history line {line_no}")


def _clock() -> datetime:
    return datetime.now(timezone.utc)


def _cutover_boundary(evidence: str | None) -> tuple[datetime, str]:
    """Use an operator-attested exclusive cutoff in the legacy service's offset."""
    try:
        if not isinstance(evidence, str) or not _CUTOFF_FORMAT.fullmatch(evidence) or evidence.endswith("-00:00"):
            raise ValueError
        cutoff = datetime.fromisoformat(evidence)
        utc_cutoff = cutoff.astimezone(timezone.utc)
        if utc_cutoff > _clock():
            raise ValueError
        first_safe = ((utc_cutoff - timedelta(microseconds=1)).date() + timedelta(days=1)).isoformat()
    except (ValueError, OverflowError):
        raise StorageError("cutover_boundary_unverified: supply the verified legacy intake cutoff with offset") from None
    return cutoff, first_safe


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _json_object(text):
    obj = json.loads(text, object_pairs_hook=_unique_fields)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


@dataclass
class ImportPlan:
    state: dict
    records: list[dict]
    checksums: tuple[str, str]
    legacy_cutoff: str
    first_safe_utc_day: str

    @property
    def digest(self) -> str:
        return sha("".join(self.checksums).encode("ascii"))

    def summary(self) -> dict:
        return {"digest": self.digest, "source_checksums": dict(zip(LEGACY_NAMES, self.checksums)),
                "rounds": len(self.records), "session": self.state["session"],
                "round": self.state["round"], "legacy_local_day": self.state.get("strong_day"),
                "legacy_calls": self.state.get("strong_calls"), "legacy_cutoff": self.legacy_cutoff,
                "first_safe_utc_day": self.first_safe_utc_day}


def _read_sources(root: Path) -> tuple[bytes, bytes]:
    try:
        return tuple((root / name).read_bytes() for name in LEGACY_NAMES)
    except OSError:
        raise StorageError("both legacy sources must be readable") from None


def _repeat_state(row: dict, previous: tuple[str | None, int], line_no: int) -> tuple[str | None, int]:
    verifier = row["verifier"]
    status, rule = verifier["status"], row["rule"]
    if (status, rule) in {
        ("skipped", "stop"), ("skipped", "self_reported"), ("skipped", "max_rounds"),
    } and row["verdict"] == "blocked":
        return previous
    if status == "pass" and rule in {"next_task", "all_done"} and verifier.get("signature") is None:
        return None, 0
    if status in {"fail", "error"} and rule in {"fix_failure", "repeat_error"}:
        current = signature(verifier.get("signature"))
        if current is not None:
            return current, previous[1] + 1 if current == previous[0] else 1
    raise StorageError(f"legacy_repeat_evidence_invalid: history line {line_no}")


def plan_import(root: Path, *, legacy_cutoff: str | None = None) -> ImportPlan:
    state_bytes, history_bytes = _read_sources(root)
    try:
        state = _json_object(state_bytes)
        if any(count(state.get(key)) is None for key in ("session", "round", "same_count")):
            raise ValueError
        if type(state.get("open")) is not bool or "last_signature" not in state:
            raise ValueError
        if state["last_signature"] is not None and signature(state["last_signature"]) is None:
            raise ValueError
        if state["same_count"] > state["round"]:
            raise ValueError
        if bool(state["last_signature"]) != bool(state["same_count"]):
            raise ValueError
        if ("strong_day" in state) != ("strong_calls" in state):
            raise ValueError
        legacy_day = None
        if "strong_day" in state:
            day, calls = state["strong_day"], state["strong_calls"]
            if not isinstance(day, str) or count(calls) is None:
                raise ValueError
            if day:
                legacy_day = date.fromisoformat(day)
                if legacy_day.isoformat() != day:
                    raise ValueError
            elif calls:
                raise ValueError
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise StorageError("invalid legacy state or budget date") from None

    try:
        lines = history_bytes.decode("utf-8").split("\n")
    except UnicodeError:
        raise StorageError("legacy history is not UTF-8") from None
    records = []
    seen = set()
    repeat_state = (None, 0)
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = _json_object(line)
            if not all(count(row[key]) and count(row[key]) < 2**63 - 1 for key in ("session", "round")):
                raise ValueError
            fields = ((row["verdict"], VERDICTS), (row["rule"], RULES),
                      (row["source"], SOURCES), (row["verifier"]["status"], STATUSES))
            if not all(code(value, allowed) for value, allowed in fields):
                raise ValueError
            stamp = datetime.fromisoformat(row["ts"])
            if stamp.utcoffset() != timedelta(0):
                raise ValueError
            row["ts"] = stamp.isoformat()
        except (KeyError, TypeError, ValueError, RecursionError):
            raise StorageError(f"malformed legacy history record at line {line_no}") from None
        current = (row["session"], row["round"])
        if current in seen:
            raise StorageError(f"duplicate legacy round at line {line_no}")
        expected = (1, 1)
        if records:
            last = records[-1]
            expected = ((last["session"], last["round"] + 1) if last["verdict"] == "continue"
                        else (last["session"] + 1, 1))
        if current != expected:
            raise StorageError(f"legacy session/round ordering mismatch at line {line_no}")
        if row["round"] == 1:
            repeat_state = (None, 0)
        repeat_state = _repeat_state(row, repeat_state, line_no)
        _validate_decision(row, line_no)
        seen.add(current)
        records.append(safe_history(row))
    last = records[-1] if records else {"session": 0, "round": 0, "verdict": None}
    if (state["session"], state["round"], state["open"]) != (
        last["session"], last["round"], last["verdict"] == "continue"
    ):
        raise StorageError("legacy state/history watermark mismatch")
    if (state["last_signature"], state["same_count"]) != repeat_state:
        raise StorageError("legacy_repeat_counter_mismatch: reconcile state and current session history")
    cutoff, first_safe = _cutover_boundary(legacy_cutoff)
    if ((legacy_day is not None and legacy_day > cutoff.date()) or
            any(datetime.fromisoformat(row["ts"]) >= cutoff for row in records)):
        raise StorageError("cutover_boundary_unverified: cutoff conflicts with legacy data")
    return ImportPlan(state, records, (sha(state_bytes), sha(history_bytes)), cutoff.isoformat(), first_safe)


def import_legacy(root: Path, *, dry_run: bool, legacy_cutoff: str | None = None) -> dict:
    plan = plan_import(root, legacy_cutoff=legacy_cutoff)
    destination = root / DB_NAME
    if destination.exists():
        with closing(connect(destination, "ro")) as db:
            validate_schema(db)
            existing = db.execute(
                "SELECT legacy_cutoff, first_safe_utc_day FROM legacy_imports WHERE digest=?",
                (plan.digest,),
            ).fetchone()
            if existing:
                if tuple(existing) != (plan.legacy_cutoff, plan.first_safe_utc_day):
                    raise StorageError("cutover_boundary_mismatch: existing import has a different cutoff")
                return {**plan.summary(), "status": "already_imported"}
        raise StorageError("destination exists without matching legacy import")
    with TemporaryDirectory(prefix=".supervisor-import-", dir=root if not dry_run else None) as work:
        staged = Path(work) / DB_NAME
        _stage(staged, plan)
        if not dry_run:
            if tuple(map(sha, _read_sources(root))) != plan.checksums:
                raise StorageError("legacy sources changed during import")
            # Atomic publication that refuses to overwrite an existing authority.
            publish_new(staged, destination)
    return {**plan.summary(), "status": "dry_run_ok" if dry_run else "imported"}


def _stage(staged: Path, plan: ImportPlan) -> None:
    with closing(connect(staged, "rwc")) as db:
        db.execute("BEGIN IMMEDIATE")
        initialize(db)
        sessions = {}
        for revision, row in enumerate(plan.records, 1):
            db.execute(
                "INSERT INTO rounds(workflow_id, session_no, round_no, verdict, history_json, origin) "
                "VALUES (1, ?, ?, ?, ?, 'legacy')",
                (row["session"], row["round"], row["verdict"], json.dumps(row, allow_nan=False)),
            )
            sessions[row["session"]] = (row, revision)
        for (row, revision) in sessions.values():
            is_current = row["session"] == plan.state["session"]
            db.execute("INSERT INTO sessions VALUES (1, ?, ?, ?, ?, ?, ?)", (
                row["session"], row["round"], plan.state["last_signature"] if is_current else None,
                plan.state["same_count"] if is_current else None, row["verdict"] == "continue", revision,
            ))
        db.execute(
            "INSERT INTO legacy_imports(digest, state_checksum, history_checksum, records, imported_at,"
            " legacy_cutoff, first_safe_utc_day, legacy_local_day, legacy_calls)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (plan.digest, *plan.checksums, len(plan.records), utc_now(), plan.legacy_cutoff,
             plan.first_safe_utc_day, plan.state.get("strong_day"), plan.state.get("strong_calls")),
        )
        db.commit()
        validate_contents(db)
