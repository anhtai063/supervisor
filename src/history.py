"""Allowlisted history fields shared by live rounds and legacy import."""
from __future__ import annotations

import math
import re

VERDICTS = {"continue", "blocked", "done"}
RULES = {"stop", "self_reported", "max_rounds", "repeat_error", "fix_failure", "next_task", "all_done",
         "coverage_gap", "coverage_invalid", "human_po_required"}
SOURCES = {"hard_rule", "hard_rule_fallback", "llm", "external_mcp", "external_api"}
STATUSES = {"pass", "fail", "error", "skipped"}
COVERAGE_STATUSES = {"unknown", "gap", "complete", "invalid"}
PHASES = {"build", "test", "commit", "git", "tasks", "config", "internal"}
FALLBACKS = {"llm_config", "daily_strong_budget", "invalid_json", "timeout", "http_error",
             "network_error", "local_io", "rejected_verdict", "unsafe_instruction",
             "irrelevant_or_empty_instruction", "provider_unavailable", "delegation_rejected"}
_OID = re.compile(r"[0-9a-f]{7,40}")
_SIGNATURE = re.compile(r"[0-9a-f]{40}")


def code(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def oid(value):
    return value if isinstance(value, str) and _OID.fullmatch(value) else None


def signature(value):
    return value if isinstance(value, str) and _SIGNATURE.fullmatch(value) else None


def count(value):
    return value if type(value) is int and 0 <= value <= 2**63 - 1 else None


def safe_history(record: dict) -> dict:
    verifier = record["verifier"]
    verdict = record["verdict"]
    rule = record["rule"]
    source = record["source"]
    status = verifier["status"]
    resolved = oid(verifier.get("resolved_commit"))
    requested = oid(record.get("commit"))
    if verdict == "blocked":
        instruction = "Dừng làm việc và báo người dùng."
    elif verdict == "done":
        instruction = "Kết thúc lượt và báo hoàn thành."
    elif source == "llm" and not record.get("fallback_reason"):
        instruction = "Tiếp tục theo chỉ thị đã trả trong MCP."
    elif rule == "fix_failure":
        instruction = "Sửa lỗi kiểm chứng rồi gửi báo cáo mới."
    else:
        instruction = "Tiếp tục task kế tiếp rồi gửi báo cáo."
    safe = {
        "ts": record["ts"], "session": record["session"], "round": record["round"],
        "commit": requested if resolved and requested and resolved.startswith(requested) else None,
        "verifier": {"status": status},
        "verdict": verdict, "rule": rule, "source": source, "final_instruction": instruction,
    }
    if status != "skipped":
        exit_code = verifier.get("exit_code")
        duration = verifier.get("duration_sec")
        safe["verifier"].update(
            phase=code(verifier.get("phase"), PHASES),
            exit_code=exit_code if type(exit_code) is int and -(2**31) <= exit_code < 2**32 else None,
            timed_out=verifier.get("timed_out") is True,
            signature=signature(verifier.get("signature")),
            duration_sec=duration if type(duration) in (int, float) and 0 <= duration <= 10**9
            and math.isfinite(duration) else None,
            resolved_commit=resolved,
        )
    for field, allowed in (("fallback_reason", FALLBACKS), ("llm_verdict", VERDICTS),
                           ("overruled_by", RULES), ("coverage_status", COVERAGE_STATUSES)):
        if (value := code(record.get(field), allowed)) is not None:
            safe[field] = value
    for field in ("coverage_manifest_revision", "coverage_missing_count"):
        if (value := count(record.get(field))) is not None:
            safe[field] = value
    if isinstance(usage := record.get("usage"), dict):
        values = {key: value for key in ("prompt_tokens", "completion_tokens")
                  if (value := count(usage.get(key))) is not None}
        if values:
            safe["usage"] = values
    return safe
