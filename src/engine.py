"""Một vòng báo cáo: state -> (verifier) -> luật cứng -> history -> JSON trả về."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import replace
from http.client import HTTPException
from urllib.request import Request, urlopen

import rules
import llm
from config import Config
from history import History, utc_now
from state import SessionState
from verifier import COMMIT_RE, VerifyResult, Verifier

log = logging.getLogger("supervisor.engine")
_BLOCKED_PREFIX = "BLOCKED:"
_HISTORY_TEXT_LIMIT = 600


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
        summary = summary.strip()
        blocked_reason = None
        if summary.startswith(_BLOCKED_PREFIX):
            blocked_reason = summary[len(_BLOCKED_PREFIX):].strip()[:500]
        async with self._lock:
            response, task = await self._round(commit, blocked_reason, summary, test_output)
        if response["verdict"] in {"blocked", "done"} and self.cfg.notify_url:
            payload = {
                **{key: value for key, value in response.items() if key != "next_instruction"},
                "assessment": llm.mask(response["assessment"], self.cfg)[:500],
                "task": llm.mask(task, self.cfg)[:200],
                "commit": self._hide_llm_key(commit) if COMMIT_RE.fullmatch(commit) else "",
            }
            await asyncio.to_thread(self._notify, payload)
        return json.dumps(response, ensure_ascii=False)

    async def _round(self, commit: str, blocked_reason: str | None, summary: str,
                     test_output: str) -> tuple[dict[str, str], str]:
        cfg = self.cfg
        ctx = self.state.next_round()
        stop = self._stop_exists()

        result: VerifyResult | None = None
        if rules.needs_verification(
            stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
            blocked_reason=blocked_reason,
        ):
            result = await asyncio.to_thread(self.verifier.verify, commit)

        d = rules.decide(
            stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
            max_same_error=cfg.max_same_error, result=result,
            prev_signature=ctx.prev_signature, prev_same_count=ctx.prev_same_count,
            blocked_reason=blocked_reason,
        )
        metadata = {"source": "hard_rule"}
        tasks_md = (result.tasks_md or "") if result else ""
        if d.verdict == "continue" and result and (cfg.llm_url or cfg.llm_key):
            if not tasks_md:
                tasks_md = llm.project_text(cfg.repo_path, "TASKS.md")
            d, metadata = await self._refine(d, result, summary, test_output, tasks_md)
        self.state.record(ctx, d.last_signature, d.same_count, keep_open=(d.verdict == "continue"))
        response = {
            "verdict": d.verdict, "assessment": d.assessment, "next_instruction": d.next_instruction,
        }
        if d.rule == "self_reported":
            response.update(rule=d.rule, source="hard_rule")
        for key in ("assessment", "next_instruction"):
            response[key] = self._hide_llm_key(response[key])
        metadata["final_instruction"] = self._history_text(response["next_instruction"])
        self._log_history(ctx, commit, result, d, metadata)
        if not tasks_md and cfg.notify_url and d.verdict in {"blocked", "done"}:
            tasks_md = llm.project_text(cfg.repo_path, "TASKS.md")
        task = rules.next_task(tasks_md)
        return response, task.text if task else ""

    def _hide_llm_key(self, text: str) -> str:
        return text.replace(self.cfg.llm_key, "[REDACTED]") if self.cfg.llm_key else text

    def _history_text(self, text: str) -> str:
        return llm.mask(text, self.cfg)[:_HISTORY_TEXT_LIMIT]

    async def _refine(self, decision, result, summary, test_output, tasks_md):
        cfg = self.cfg
        metadata = {"source": "hard_rule_fallback"}
        usage = {}
        try:
            if not cfg.llm_url or not cfg.llm_key:
                raise llm.LLMError("llm_config")
            prompt = llm.messages(cfg, summary, test_output, result, self.history.recent(), tasks_md)
            for attempt in range(2):
                if not self.state.reserve_strong_call(cfg.daily_strong_budget):
                    raise llm.LLMError("daily_strong_budget")
                metadata.setdefault("assessment", None)
                metadata.setdefault("next_instruction", None)
                reply = await asyncio.wait_for(asyncio.to_thread(llm.complete, cfg, prompt), llm.TIMEOUT)
                if reply.model is not None:
                    metadata["model"] = reply.model
                for key, value in reply.usage.items():
                    usage[key] = usage.get(key, 0) + value
                if usage:
                    metadata["usage"] = usage
                fields = llm.decode_object(reply.text)
                if fields is not None:
                    for key in ("assessment", "next_instruction"):
                        value = fields.get(key)
                        if isinstance(value, str):
                            metadata[key] = self._history_text(value)
                proposal = llm.validate_proposal(fields)
                if proposal is not None:
                    break
                if attempt:
                    raise llm.LLMError("invalid_json")
                prompt = [*prompt, {"role": "user", "content": "Chỉ trả JSON."}]
        except (llm.LLMError, TimeoutError, OSError) as exc:
            metadata["fallback_reason"] = (
                str(exc) if isinstance(exc, llm.LLMError) else
                "timeout" if isinstance(exc, TimeoutError) else "local_io"
            )
            return decision, metadata

        verdict = proposal["verdict"]
        instruction = proposal["next_instruction"].strip()
        assessment = proposal["assessment"].strip()
        if verdict == "done" or not rules.llm_instruction_is_safe(instruction):
            metadata["fallback_reason"] = "rejected_verdict" if verdict == "done" else "unsafe_instruction"
            metadata["llm_verdict"] = verdict
            metadata["overruled_by"] = decision.rule
            return decision, metadata
        if verdict == "blocked":
            instruction = rules._HALT
        elif not instruction or (result.status != "pass" and not rules.addresses_failure(instruction, result)):
            instruction = decision.next_instruction
            metadata["fallback_reason"] = "irrelevant_or_empty_instruction"
        else:
            instruction = llm.mask(instruction, cfg)[:1500]
        metadata["source"] = "llm"
        return replace(decision, verdict=verdict, next_instruction=instruction,
                       assessment=llm.mask(assessment, cfg)[:1500] or decision.assessment), metadata

    def _notify(self, response: dict[str, str]) -> None:
        try:
            request = Request(
                self.cfg.notify_url,
                data=json.dumps(response, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=5):
                pass
        except (OSError, ValueError, HTTPException):
            log.warning("không gửi được thông báo qua NOTIFY_URL")

    def _log_history(self, ctx, commit, result, d, metadata) -> None:
        if result is None:
            ver = {"status": "skipped"}
        else:
            ver = {
                "status": result.status, "phase": result.phase, "exit_code": result.exit_code,
                "timed_out": result.timed_out, "signature": result.signature,
                "duration_sec": result.duration_sec,
                "resolved_commit": self._hide_llm_key(result.resolved_commit) if result.resolved_commit else None,
            }
        try:
            self.history.append({
                "ts": utc_now(), "session": ctx.session, "round": ctx.round_no,
                "commit": self._hide_llm_key(commit)[:100] if isinstance(commit, str) else None,
                "verifier": ver, "verdict": d.verdict, "rule": d.rule, **metadata,
            })
        except OSError:
            log.exception("không ghi được history.jsonl")
