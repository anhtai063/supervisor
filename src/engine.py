"""Một vòng báo cáo: state -> (verifier) -> luật cứng -> history -> JSON trả về."""
from __future__ import annotations

import asyncio
import json
import logging
import os

import rules
from config import Config
from history import History, utc_now
from state import SessionState
from verifier import VerifyResult, Verifier

log = logging.getLogger("supervisor.engine")


class Engine:
    def __init__(self, config: Config, verifier: Verifier | None = None):
        self.cfg = config
        self.verifier = verifier or Verifier(
            config.repo_path, config.build_cmd, config.test_cmd, config.test_timeout_sec
        )
        self.history = History(os.path.join(config.data_dir, "history.jsonl"))
        self.state = SessionState(os.path.join(config.data_dir, "state.json"))
        self._lock = asyncio.Lock()  # tuần tự hóa cả vòng (state + verify)

    def _stop_exists(self) -> bool:
        return bool(self.cfg.repo_path) and os.path.exists(os.path.join(self.cfg.repo_path, "STOP"))

    async def report_and_wait(self, summary: str, commit: str, test_output: str = "") -> str:
        # summary và test_output cố ý không dùng ở GĐ B: không tin lời tự báo của Codex.
        del summary, test_output
        async with self._lock:
            return await self._round(commit)

    async def _round(self, commit: str) -> str:
        cfg = self.cfg
        ctx = self.state.next_round()
        stop = self._stop_exists()

        result: VerifyResult | None = None
        if rules.needs_verification(stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds):
            result = await asyncio.to_thread(self.verifier.verify, commit)

        d = rules.decide(
            stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
            max_same_error=cfg.max_same_error, result=result,
            prev_signature=ctx.prev_signature, prev_same_count=ctx.prev_same_count,
        )
        self.state.record(ctx, d.last_signature, d.same_count, keep_open=(d.verdict == "continue"))
        self._log_history(ctx, commit, result, d)
        return json.dumps(
            {"verdict": d.verdict, "assessment": d.assessment, "next_instruction": d.next_instruction},
            ensure_ascii=False,
        )

    def _log_history(self, ctx, commit, result, d) -> None:
        if result is None:
            ver = {"status": "skipped"}
        else:
            ver = {
                "status": result.status, "phase": result.phase, "exit_code": result.exit_code,
                "timed_out": result.timed_out, "signature": result.signature,
                "duration_sec": result.duration_sec, "resolved_commit": result.resolved_commit,
            }
        try:
            self.history.append({
                "ts": utc_now(), "session": ctx.session, "round": ctx.round_no,
                "commit": commit[:100] if isinstance(commit, str) else None,
                "verifier": ver, "verdict": d.verdict, "rule": d.rule, "source": "hard_rule",
            })
        except OSError:
            log.exception("không ghi được history.jsonl")
