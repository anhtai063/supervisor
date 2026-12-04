"""Trạng thái phiên (đếm vòng, đếm lỗi lặp) lưu trong state.json.

Phiên đóng khi một vòng trả "blocked" hoặc "done"; lần gọi kế tiếp mở phiên mới.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date
from typing import Optional

log = logging.getLogger("supervisor.state")


@dataclass(frozen=True)
class RoundContext:
    session: int
    round_no: int
    prev_signature: Optional[str]
    prev_same_count: int


def _fresh() -> dict:
    return {
        "session": 0, "round": 0, "last_signature": None, "same_count": 0, "open": False,
        "strong_day": "", "strong_calls": 0,
    }


class SessionState:
    def __init__(self, path: str):
        self.path = path
        self._d = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            ok = (
                isinstance(d, dict)
                and isinstance(d.get("session"), int) and isinstance(d.get("round"), int)
                and isinstance(d.get("same_count"), int) and isinstance(d.get("open"), bool)
                and (d.get("last_signature") is None or isinstance(d.get("last_signature"), str))
            )
            if ok:
                state = {k: d.get(k, default) for k, default in _fresh().items()}
                if not isinstance(state["strong_day"], str):
                    state["strong_day"] = ""
                if type(state["strong_calls"]) is not int or state["strong_calls"] < 0:
                    state["strong_calls"] = 0
                return state
            log.warning("state.json sai định dạng, bắt đầu lại từ trạng thái trống")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            log.warning("không đọc được state.json, bắt đầu lại từ trạng thái trống")
        return _fresh()

    def next_round(self) -> RoundContext:
        """Tính ngữ cảnh vòng kế tiếp (mở phiên mới nếu phiên trước đã đóng). Không ghi gì."""
        d = self._d
        if not d["open"]:
            return RoundContext(d["session"] + 1, 1, None, 0)
        return RoundContext(d["session"], d["round"] + 1, d["last_signature"], d["same_count"])

    def record(self, ctx: RoundContext, last_signature: Optional[str], same_count: int, keep_open: bool) -> None:
        self._d.update({
            "session": ctx.session, "round": ctx.round_no,
            "last_signature": last_signature, "same_count": same_count, "open": keep_open,
        })
        try:
            self._save()
        except OSError:
            log.exception("không ghi được state.json (vẫn giữ trạng thái trong bộ nhớ)")

    def reserve_strong_call(self, limit: int) -> bool:
        today = date.today().isoformat()
        calls = self._d["strong_calls"] if self._d["strong_day"] == today else 0
        if calls >= limit:
            return False
        self._d.update(strong_day=today, strong_calls=calls + 1)
        self._save()
        return True

    def _save(self) -> None:
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._d, f)
        os.replace(tmp, self.path)
