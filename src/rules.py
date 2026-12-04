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
from dataclasses import dataclass
from typing import Optional

from verifier import VerifyResult

_TASK_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s*(.*?)\s*$")
_UNSAFE_INSTRUCTION = re.compile(
    r"\b(?:push|sudo|chmod|chown|regedit|systemctl|setx|runas|docker|ssh|scp|curl|wget)\b"
    r"|\b(?:secret|password|credential|api[ _-]?key|token|mat khau|bi mat|processenv)\b"
    r"|\b(?:system settings|system configuration|cau hinh he thong|outside|ngoai thu muc|ngoai du an)\b"
    r"|(?:^|[\s'\x22`=(])(?:[/~\\]|[a-z]:[/\\])|\.\.[/\\]|(?:\$|%)[a-z_]\w*"
    r"|\.(?:env|ssh|aws)\b|\b(?:skip|ignore|disable|delete|remove|bo qua|xoa|tat)\b.{0,40}\btests?\b"
    r"|\b(?:pytest\.mark\.(?:skip|xfail)|unittest\.skip|test-?skip)\b"
)


def _normalized(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold()).replace("đ", "d")
    return "".join(char for char in text if unicodedata.category(char) not in {"Mn", "Cf"})


def llm_instruction_is_safe(text: str) -> bool:
    return not _UNSAFE_INSTRUCTION.search(_normalized(text))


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
    phase = patterns.get(result.phase)
    details = set(re.findall(r"\b[\w.-]+(?:Error|Exception|\.(?:py|js|ts|cs|go|rs))\b", result.log_tail))
    return bool((phase and re.search(phase, text)) or any(_normalized(item) in text for item in details))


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


_HALT = (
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
            _HALT, "stop", *keep,
        )
    # 2. Codex tự báo bị kẹt
    if blocked_reason is not None:
        return Decision("blocked", blocked_reason, _HALT, "self_reported", *keep)

    # 3. vượt số vòng
    if round_no > max_rounds:
        return Decision(
            "blocked",
            f"Phiên đã vượt giới hạn {max_rounds} vòng (đang ở vòng {round_no}).",
            _HALT, "max_rounds", *keep,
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
                f"{_HALT}\n\nLỗi cuối cùng:\n{result.log_tail}",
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
        return f"bước {r.phase} vượt quá thời gian cho phép"
    return f"bước {r.phase} lỗi (mã thoát {r.exit_code})"


def _fix_instruction(r: VerifyResult) -> str:
    if r.status == "error":
        head = (
            "Verifier không kiểm chứng được commit của bạn. Kiểm tra commit đã được push "
            "lên remote chưa, hash có đúng không (7 đến 40 ký tự hex thường), và TASKS.md "
            "có trong commit. Sửa rồi gọi lại report_and_wait."
        )
    elif r.timed_out:
        head = (
            f"Bước {r.phase} bị dừng vì quá thời gian. Tìm chỗ treo hoặc chạy quá chậm, sửa, "
            "chạy lại, commit và push, rồi gọi lại report_and_wait."
        )
    else:
        head = (
            f"Bước {r.phase} thất bại (mã thoát {r.exit_code}). Sửa đúng lỗi dưới đây, chạy lại "
            "test cho đến khi pass, commit và push, rồi gọi lại report_and_wait."
        )
    return f"{head}\n\n--- đuôi log ---\n{r.log_tail}"
