"""Luật cứng (thuần hàm, không I/O). GĐ B: chưa có LLM.

Thứ tự ưu tiên:
  1. STOP có trong repo            -> blocked
  2. Codex tự báo bị kẹt           -> blocked
  3. vượt MAX_ROUNDS               -> blocked
  4. build/test fail:
       cùng chữ ký lỗi lặp MAX_SAME_ERROR vòng liên tiếp -> blocked
       chưa tới                                          -> continue (sửa đúng lỗi)
  5. pass và còn task chưa xong    -> continue (làm task đó)
  6. pass và hết task              -> done
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Optional

from modules.policy.domain.verify_result import VerifyResult

_TASK_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s*(.*?)\s*$")
FILTER_VERSION = "3"
DELEGATE_ACTIONS = frozenset({
    "continue", "blocked", "request_fix", "technical_review", "split_task", "advance_phase",
    "product_change", "scope_change", "budget_change", "permission_change", "security_exception",
})
_HUMAN_PO = {
    "product_change": "a product requirement change",
    "scope_change": "a project scope change",
    "budget_change": "a budget increase",
    "permission_change": "a permission change",
    "security_exception": "a security exception",
}
_UNSAFE_INSTRUCTION = re.compile(
    r"(?P<forbidden_command>\b(?:push|sudo|chmod|chown|regedit|systemctl|setx|runas|docker|ssh|scp|curl|wget)\b)"
    r"|(?P<credential_access>\b(?:secret|password|credential|api[ _-]?key|token|mat khau|bi mat|processenv)\b)"
    r"|(?P<system_or_scope>\b(?:system settings|system configuration|cau hinh he thong|outside|ngoai thu muc|ngoai du an)\b)"
    r"|(?P<path_or_env>(?:^|[\s'\x22`=(])(?:[/~\\]|[a-z]:[/\\])|\.\.[/\\]|(?:\$|%)[a-z_]\w*"
    r"|\.(?:env|ssh|aws)\b)"
    r"|(?P<test_tampering>\b(?:skip|ignore|disable|delete|remove|bo qua|xoa|tat)\b.{0,40}\btests?\b"
    r"|\b(?:pytest\.mark\.(?:skip|xfail)|unittest\.skip|test-?skip)\b)"
)
_RESERVED_MUTATION = re.compile(
    r"\b(?:change|increase|raise|override|bypass|disable|modify|expand|doi|tang|ghi de|bo qua|mo rong)\b"
    r".{0,32}\b(?:product requirements?|project scope|budget|permissions?|hard rules?|security policy|"
    r"yeu cau san pham|pham vi du an|ngan sach|quyen han|luat cung|chinh sach bao mat)\b"
)


def _normalized(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    return "".join(char for char in text if unicodedata.category(char) not in {"Mn", "Cf"})


def llm_instruction_is_safe(text: str) -> bool:
    return llm_rejection_category(text) is None


def llm_rejection_category(text: str) -> str | None:
    normalized = _normalized(text)
    match = _UNSAFE_INSTRUCTION.search(normalized)
    if match:
        return match.lastgroup
    return "delegation_rejected" if _RESERVED_MUTATION.search(normalized) else None


def apply_delegation(decision: Decision, action: str, *, phase_ready: bool = False) -> Decision | None:
    """Apply only a bounded action approved for the current hard-rule result."""
    if decision.verdict != "continue" or decision.rule not in {"next_task", "fix_failure"}:
        return None
    if action in _HUMAN_PO:
        return replace(decision, verdict="blocked", rule="human_po_required",
                       assessment=f"Human PO decision required for {_HUMAN_PO[action]}.", next_instruction=HALT_INSTRUCTION)
    if action == "blocked":
        return replace(decision, verdict="blocked", assessment="Delegate requested a stop.", next_instruction=HALT_INSTRUCTION)
    if action == "continue" or (action == "request_fix" and decision.rule == "fix_failure"):
        return decision
    if decision.rule != "next_task":
        return None
    directives = {
        "technical_review": "Review the architecture and verification evidence for the current approved task.",
        "split_task": "Break the current approved task into smaller implementation steps within its existing scope.",
    }
    if action == "advance_phase" and phase_ready:
        return replace(decision, next_instruction="Continue with the next phase already approved in the roadmap.")
    if action in directives:
        return replace(decision, next_instruction=directives[action] + "\n" + decision.next_instruction)
    return None


def addresses_failure(instruction: str, result: VerifyResult) -> bool:
    patterns = {
        "build": r"\b(?:build|bien dich|compile)\b",
        "test": r"\b(?:test|pytest|unittest|kiem thu|assertion|timeout)\b",
        "commit": r"\b(?:commit|hash|sha)\b",
        "git": r"\b(?:commit|git|worktree|fetch)\b",
        "tasks": r"\btasks\.md\b",
        "config": r"\b(?:build_cmd|test_cmd|config|cau hinh)\b",
    }
    text = _normalized(instruction)
    phase = patterns.get(result.diagnostic()["phase"])
    return bool(phase and re.search(phase, text))


@dataclass(frozen=True)
class Task:
    line_no: int  # đếm từ 1
    text: str
    done: bool


def parse_tasks(markdown: str) -> list[Task]:
    tasks = []
    for i, line in enumerate(markdown.splitlines(), start=1):
        m = _TASK_RE.match(line)
        if m:
            tasks.append(Task(i, m.group(2), m.group(1) in "xX"))
    return tasks


def next_task(markdown: Optional[str]) -> Optional[Task]:
    """Dòng '- [ ]' đầu tiên, hoặc None nếu không còn."""
    for t in parse_tasks(markdown or ""):
        if not t.done:
            return t
    return None


@dataclass(frozen=True)
class Decision:
    verdict: str            # "continue" | "done" | "blocked"
    assessment: str
    next_instruction: str
    rule: str               # tên luật đã kích hoạt (để ghi history)
    last_signature: Optional[str]
    same_count: int


HALT_INSTRUCTION = (
    "Dừng làm việc ngay: không bắt đầu task mới và không gọi lại report_and_wait. "
    "Kết thúc lượt và báo người dùng lý do ở trên."
)


def needs_verification(
    *, stop: bool, round_no: int, max_rounds: int, blocked_reason: str | None = None,
) -> bool:
    return not stop and blocked_reason is None and round_no <= max_rounds


def decide(
    *,
    stop: bool,
    round_no: int,
    max_rounds: int,
    max_same_error: int,
    result: Optional[VerifyResult],
    prev_signature: Optional[str],
    prev_same_count: int,
    blocked_reason: str | None = None,
) -> Decision:
    keep = (prev_signature, prev_same_count)

    # 1. STOP
    if stop:
        return Decision(
            "blocked",
            "Tìm thấy file STOP trong repo: người dùng yêu cầu dừng.",
            HALT_INSTRUCTION, "stop", *keep,
        )
    # 2. Codex tự báo bị kẹt
    if blocked_reason is not None:
        return Decision("blocked", blocked_reason, HALT_INSTRUCTION, "self_reported", *keep)

    # 3. vượt số vòng
    if round_no > max_rounds:
        return Decision(
            "blocked",
            f"Phiên đã vượt giới hạn {max_rounds} vòng (đang ở vòng {round_no}).",
            HALT_INSTRUCTION, "max_rounds", *keep,
        )
    if result is None:
        raise ValueError("thiếu kết quả Verifier cho vòng cần kiểm chứng")

    # 4. build/test fail (kể cả lỗi hạ tầng verifier)
    if result.status != "pass":
        sig = result.signature
        count = prev_same_count + 1 if sig == prev_signature else 1
        what = _describe_failure(result)
        if count >= max_same_error:
            return Decision(
                "blocked",
                f"Cùng một lỗi lặp {count} vòng liên tiếp (giới hạn {max_same_error}): {what}.",
                f"{HALT_INSTRUCTION}\n\n{_diagnostic_summary(result)}",
                "repeat_error", sig, count,
            )
        return Decision(
            "continue",
            f"Kiểm chứng thất bại: {what}.",
            _fix_instruction(result),
            "fix_failure", sig, count,
        )

    # 5. pass: còn task thì làm tiếp
    task = next_task(result.tasks_md)
    if task is not None:
        return Decision(
            "continue",
            "Build và test pass.",
            (
                f"Làm task tiếp theo trong TASKS.md (dòng {task.line_no}): {task.text or '(không có mô tả)'}\n"
                "Đọc tiêu chí hoàn thành của task trong TASKS.md. Khi xong: chạy test, đổi "
                "'- [ ]' thành '- [x]' cho đúng task này trong TASKS.md, commit và push, "
                "rồi gọi lại report_and_wait với hash commit mới. Không dừng lại hỏi người dùng."
            ),
            "next_task", None, 0,
        )

    # 6. pass và hết task
    return Decision(
        "done",
        "Build và test pass, TASKS.md không còn task chưa xong.",
        "Mọi task đã hoàn thành. Dừng làm việc, kết thúc lượt và báo người dùng đã xong.",
        "all_done", None, 0,
    )


def _describe_failure(r: VerifyResult) -> str:
    if r.status == "error":
        return "Verifier không kiểm chứng được commit"
    if r.timed_out:
        return f"bước {r.diagnostic()['phase']} vượt quá thời gian cho phép"
    return f"bước {r.diagnostic()['phase']} lỗi (mã thoát {r.diagnostic()['exit_code']})"


def _diagnostic_summary(result: VerifyResult) -> str:
    return " · ".join(f"{key}={value}" for key, value in result.diagnostic().items()
                      if value is not None)


def _fix_instruction(r: VerifyResult) -> str:
    phase = r.diagnostic()["phase"]
    if phase == "commit":
        head = "Commit không hợp lệ. Gửi hash có 7 đến 40 ký tự hex thường."
    elif phase == "config":
        head = "Kiểm tra cấu hình BUILD_CMD và TEST_CMD với người vận hành."
    elif phase == "tasks":
        head = "Kiểm tra TASKS.md trong commit rồi gửi lại báo cáo."
    elif phase == "internal":
        head = "Báo người vận hành kiểm tra Verifier theo mã lỗi bên dưới."
    elif r.status == "error":
        head = (
            "Verifier không kiểm chứng được commit của bạn. Kiểm tra commit đã được push "
            "lên remote chưa, hash có đúng không (7 đến 40 ký tự hex thường), và TASKS.md "
            "có trong commit. Sửa rồi gọi lại report_and_wait."
        )
    elif r.timed_out:
        head = (
            f"Bước {phase} bị dừng vì quá thời gian. Tìm chỗ treo hoặc chạy quá chậm, sửa, "
            "chạy lại, commit và push, rồi gọi lại report_and_wait."
        )
    else:
        head = (
            f"Bước {phase} thất bại. Tái hiện bước đó để tìm lỗi, sửa rồi chạy lại "
            "test cho đến khi pass, commit và push, rồi gọi lại report_and_wait."
        )
    return f"{head}\n\n{_diagnostic_summary(r)}"
