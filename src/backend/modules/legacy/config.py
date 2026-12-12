"""Cấu hình hoàn toàn qua biến môi trường (có thể nạp từ file .env)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from dotenv import load_dotenv

from modules.platform.command_args import split_command

DECISION_MODES = frozenset({"internal_llm", "external_api", "external_mcp"})


def _int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise RuntimeError(f"{name} phải là số nguyên, nhận được {raw!r}") from None
    if value < minimum:
        raise RuntimeError(f"{name} phải >= {minimum}, nhận được {value}")
    return value


@dataclass(frozen=True)
class Config:
    token: str
    host: str = "0.0.0.0"
    port: int = 8765
    # --- GĐ B ---
    repo_path: str = ""
    build_cmd: str = ""          # rỗng = bỏ qua bước build
    test_cmd: str = ""
    test_timeout_sec: int = 300  # áp dụng riêng cho từng lệnh (build, test)
    max_rounds: int = 10
    max_same_error: int = 3
    data_dir: str = "."          # nơi đặt Supervisor SQLite (ngoài repo)
    notify_url: str = ""
    llm_url: str = ""
    llm_key: str = ""
    llm_model_strong: str = "strong"
    daily_strong_budget: int = 100
    coverage_mode: str = "observe"
    decision_mode: str = "internal_llm"
    decision_api_url: str = ""
    decision_api_key: str = ""
    decision_api_model: str = ""
    decision_review_token: str = ""
    decision_wait_sec: int = 30
    decision_scope: str = ""

    def __post_init__(self) -> None:
        if self.coverage_mode not in {"observe", "enforce"}:
            raise RuntimeError("SUPERVISOR_COVERAGE_MODE must be observe or enforce")
        if self.decision_mode not in DECISION_MODES:
            raise RuntimeError("SUPERVISOR_DECISION_MODE must be internal_llm, external_api, or external_mcp")
        if self.decision_review_token and self.decision_review_token == self.token:
            raise RuntimeError("decision reviewer and agent require separate credentials")
        if type(self.decision_wait_sec) is not int or not 1 <= self.decision_wait_sec <= 300:
            raise RuntimeError("SUPERVISOR_DECISION_WAIT_SEC must be between 1 and 300")
        if self.decision_scope and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", self.decision_scope):
            raise RuntimeError("invalid SUPERVISOR_DECISION_SCOPE")
        if self.decision_mode == "external_api" and self.decision_api_url:
            try:
                endpoint = urlsplit(self.decision_api_url)
                allowed = endpoint.scheme == "https" or (
                    endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
                )
                if (not allowed or not endpoint.hostname or endpoint.username or endpoint.password or
                        endpoint.query or endpoint.fragment):
                    raise ValueError
            except ValueError:
                raise RuntimeError("invalid SUPERVISOR_DECISION_API_URL") from None

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv(".env")
        token = os.environ.get("SUPERVISOR_TOKEN", "").strip()
        if not token:
            raise RuntimeError(
                "Thiếu SUPERVISOR_TOKEN. Đặt trong môi trường hoặc file .env "
                "(tạo bằng: openssl rand -hex 32)."
            )
        return cls(
            token=token,
            host=os.environ.get("SUPERVISOR_HOST", "0.0.0.0"),
            port=_int_env("SUPERVISOR_PORT", 8765),
            repo_path=os.environ.get("REPO_PATH", "").strip(),
            build_cmd=os.environ.get("BUILD_CMD", "").strip(),
            test_cmd=os.environ.get("TEST_CMD", "").strip(),
            test_timeout_sec=_int_env("TEST_TIMEOUT_SEC", 300),
            max_rounds=_int_env("MAX_ROUNDS", 10),
            max_same_error=_int_env("MAX_SAME_ERROR", 3),
            data_dir=os.environ.get("DATA_DIR", ".").strip() or ".",
            notify_url=os.environ.get("NOTIFY_URL", "").strip(),
            llm_url=os.environ.get("LLM_URL", "").strip(),
            llm_key=os.environ.get("LLM_KEY", "").strip(),
            llm_model_strong=os.environ.get("LLM_MODEL_STRONG", "strong").strip(),
            daily_strong_budget=_int_env("DAILY_STRONG_BUDGET", 100, minimum=0),
            coverage_mode=os.environ.get("SUPERVISOR_COVERAGE_MODE", "observe").strip(),
            decision_mode=os.environ.get("SUPERVISOR_DECISION_MODE", "internal_llm").strip(),
            decision_api_url=os.environ.get("SUPERVISOR_DECISION_API_URL", "").strip(),
            decision_api_key=os.environ.get("SUPERVISOR_DECISION_API_KEY", "").strip(),
            decision_api_model=os.environ.get("SUPERVISOR_DECISION_API_MODEL", "").strip(),
            decision_review_token=os.environ.get("SUPERVISOR_DECISION_REVIEW_TOKEN", "").strip(),
            decision_wait_sec=_int_env("SUPERVISOR_DECISION_WAIT_SEC", 30),
            decision_scope=os.environ.get("SUPERVISOR_DECISION_SCOPE", "").strip(),
        )

    def validate_for_verifier(self) -> None:
        """Gọi khi khởi động server thật: thiếu cấu hình thì từ chối chạy (fail closed)."""
        missing = [n for n, v in (("REPO_PATH", self.repo_path), ("TEST_CMD", self.test_cmd)) if not v]
        if missing:
            raise RuntimeError("Thiếu biến môi trường bắt buộc: " + ", ".join(missing))
        if not os.path.isdir(self.repo_path):
            raise RuntimeError(f"REPO_PATH không phải thư mục: {self.repo_path}")
        for name, cmd in (("BUILD_CMD", self.build_cmd), ("TEST_CMD", self.test_cmd)):
            if cmd:
                try:
                    split_command(cmd)
                except ValueError as e:
                    raise RuntimeError(f"{name} không hợp lệ: {e}") from None
