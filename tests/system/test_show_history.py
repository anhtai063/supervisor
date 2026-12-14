import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("flags, first", [([], 2), (["--last", "2"], 5)])
def test_show_history_sample(tmp_path, flags, first):
    script = Path(__file__).resolve().parents[2] / "tools" / "show_history.py"
    path = tmp_path / "history.jsonl"
    sample = {
        "session": 1, "commit": "a1b2c3d4e5f6", "verifier": {"status": "pass", "exit_code": 0},
        "verdict": "continue", "source": "llm", "model": "strong",
        "usage": {"prompt_tokens": 123, "completion_tokens": 42}, "assessment": "Còn task.",
        "next_instruction": "Sửa mã.\nChạy test.", "final_instruction": "Sửa mã rồi chạy test.",
    }
    rows = [{"round": n, **sample} for n in range(1, 7)]
    rows[0] = {"round": 1, "verdict": "done", "source": "hard_rule"}
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(script), *flags, str(path)],
        check=True, capture_output=True, encoding="utf-8",
    )
    assert result.stdout.startswith(f"Phiên 1 · Vòng {first}\n")
    assert result.stdout.count("Phiên 1 · Vòng") == 7 - first
    for label in (
        "Commit: a1b2c3d4", "Verifier: pass", "Mã thoát: 0", "Nguồn: llm", "Model: strong",
        "Token đầu vào: 123 · Token đầu ra: 42", "Đánh giá LLM:\n  Còn task.",
        "Chỉ thị LLM:\n  Sửa mã.\n  Chạy test.", "Chỉ thị trả cho Codex:\n  Sửa mã rồi chạy test.",
    ):
        assert label in result.stdout
