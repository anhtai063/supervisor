"""Hiển thị các vòng Supervisor gần nhất từ history.jsonl."""
import argparse
import json
from collections import deque
from pathlib import Path


def field(value):
    return "—" if value is None else str(value)


def print_text(label, value):
    # Giữ xuống dòng để dễ đọc và loại mã điều khiển từ nội dung mô hình.
    safe = "".join(char if char.isprintable() or char == "\n" else " " for char in field(value))
    print(f"{label}:")
    for line in safe.split("\n"):
        print(f"  {line}")


def show(record):
    verifier = record.get("verifier") or {}
    usage = record.get("usage") or {}
    commit = record.get("commit")
    print(f"Phiên {field(record.get('session'))} · Vòng {field(record.get('round'))}")
    print(f"Commit: {field(commit[:8] if commit else None)}")
    print(f"Verifier: {field(verifier.get('status'))} · Pha: {field(verifier.get('phase'))}"
          f" · Mã thoát: {field(verifier.get('exit_code'))}")
    print(f"Kết quả: {field(record.get('verdict'))} · Nguồn: {field(record.get('source'))}")
    print(f"Model: {field(record.get('model'))}")
    print(f"Token đầu vào: {field(usage.get('prompt_tokens'))}"
          f" · Token đầu ra: {field(usage.get('completion_tokens'))}")
    if "llm_verdict" in record:
        print(f"Kết quả LLM: {field(record['llm_verdict'])}"
              f" · Luật ghi đè: {field(record.get('overruled_by'))}")
    if "fallback_reason" in record:
        print(f"Lý do dùng luật cứng: {field(record['fallback_reason'])}")
    print_text("Đánh giá LLM", record.get("assessment"))
    print_text("Chỉ thị LLM", record.get("next_instruction"))
    print_text("Chỉ thị trả cho Codex", record.get("final_instruction"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", nargs="?", type=Path, default=Path("history.jsonl"),
                        help="đường dẫn history.jsonl (mặc định trong thư mục hiện tại)")
    parser.add_argument("--last", type=int, default=5, metavar="N",
                        help="số vòng gần nhất cần hiển thị (mặc định 5)")
    args = parser.parse_args()
    if args.last < 1:
        parser.error("--last phải lớn hơn 0")
    records = deque(maxlen=args.last)
    try:
        with args.path.open(encoding="utf-8") as history:
            for number, line in enumerate(history, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict):
                        raise ValueError
                except ValueError:
                    parser.exit(1, f"Dòng {number} trong {args.path} không phải đối tượng JSON.\n")
                records.append(record)
    except (OSError, UnicodeError) as exc:
        parser.exit(1, f"Không đọc được history: {exc}\n")
    for index, record in enumerate(records):
        if index:
            print()
        show(record)


if __name__ == "__main__":
    main()
