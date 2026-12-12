"""Một vòng báo cáo: state -> (verifier) -> luật cứng -> history -> JSON trả về."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import replace
from http.client import HTTPException
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from modules.policy.domain import rules
from modules.legacy import llm
from modules.legacy.config import Config
from modules.policy.domain.decision_context import DecisionContext
from modules.legacy.decision_provider import DecisionProvider, select_provider
from modules.legacy.storage import ExecutionClaim, Storage, StorageError, utc_now
from modules.policy.domain.task_manifest import FULL_OID, ManifestError, TaskEvidence, TaskManifest, TaskSelection
from modules.verification.application.verifier import COMMIT_RE, VerifyResult, Verifier

log = logging.getLogger("supervisor.engine")
_BLOCKED_PREFIX = "BLOCKED:"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


urlopen = build_opener(_NoRedirect).open


class Engine:
    def __init__(self, config: Config, verifier: Verifier | None = None, *,
                 decision_provider: DecisionProvider | None = None):
        self.cfg = config
        self.verifier = verifier or Verifier(
            config.repo_path, config.build_cmd, config.test_cmd, config.test_timeout_sec
        )
        self.storage = Storage(config.data_dir)
        self.decision_provider = decision_provider
        self._injected_mode = config.decision_mode
        self.worker_id = uuid4().hex
        self._lock = asyncio.Lock()  # tuần tự hóa cả vòng (state + verify)
        self._executions: set[asyncio.Task[str]] = set()

    def stop_exists(self) -> bool:
        return bool(self.cfg.repo_path) and os.path.exists(os.path.join(self.cfg.repo_path, "STOP"))

    async def report_and_wait(self, summary: str, commit: str, test_output: str = "") -> str:
        async with self._lock:
            response, delivery = await self._run_report(summary, commit, test_output)
        if delivery is not None:
            await asyncio.to_thread(self._dispatch, *delivery)
        return json.dumps(response, ensure_ascii=False)

    async def report_and_wait_v2(self, request_id: str, summary: str, commit: str,
                                 test_output: str = "", *, task_id: str | None = None,
                                 manifest_revision: int | None = None) -> str:
        # JSON framing prevents field-boundary collisions. Persist only the
        # digest and the approved response fields, never the submitted payload.
        selection = None
        fields = [summary, commit, test_output]
        if task_id is not None or manifest_revision is not None:
            if not task_id or type(manifest_revision) is not int or manifest_revision < 1:
                raise ManifestError("task ID and positive manifest revision are both required")
            selection = TaskSelection(task_id, manifest_revision)
            fields.extend((task_id, manifest_revision))
        payload = json.dumps(fields, separators=(",", ":")).encode()
        fingerprint = hashlib.sha256(payload).hexdigest()
        executable = (commit if COMMIT_RE.fullmatch(commit) else "", summary.strip().startswith(_BLOCKED_PREFIX))
        execution = asyncio.create_task(
            self._execute_report(request_id, fingerprint, executable, summary, test_output, selection),
        )
        self._executions.add(execution)
        execution.add_done_callback(self._execution_finished)
        return await asyncio.shield(execution)

    async def get_report_status(self, request_id: str, workflow_id: int = 1) -> str:
        # The configured Bearer principal only acts on the workflow served by
        # this runtime. Other IDs look unknown, even if present in SQLite.
        if workflow_id != 1:
            return json.dumps({"request_id": request_id, "status": "unknown_request", "stop_active": False})
        state = await asyncio.to_thread(self.storage.request_status, workflow_id, request_id)
        return json.dumps({"request_id": request_id, **state, "stop_active": self.stop_exists()},
                          ensure_ascii=False)

    def _execution_finished(self, execution: asyncio.Task[str]) -> None:
        self._executions.discard(execution)
        if not execution.cancelled():
            # Consume exceptions when the client disconnected before delivery.
            execution.exception()

    async def drain(self) -> None:
        if self._executions:
            await asyncio.gather(*(asyncio.shield(task) for task in self._executions), return_exceptions=True)

    async def _execute_report(self, request_id: str, fingerprint: str, executable: tuple[str, bool],
                              summary: str, test_output: str, selection: TaskSelection | None) -> str:
        async with self._lock:
            request = await asyncio.to_thread(
                self.storage.register_request, request_id, fingerprint, executable=executable,
            )
            if request.state == "finalized":
                assert request.response_json is not None
                return request.response_json
            claim = await asyncio.to_thread(self.storage.claim_request, request_id, self.worker_id)
            if claim is None:
                raise StorageError("request execution is unconfirmed; reconcile before retrying")
            blocked_reason = "Client reported a blocker." if claim.self_blocked else None
            try:
                response, delivery = await self._round(
                    claim.commit_oid, blocked_reason, summary, test_output, claim=claim, selection=selection,
                )
            except Exception:
                # If the durable commit already happened, the fence is gone
                # and this is a no-op. Ambiguous work is never re-executed.
                await asyncio.to_thread(self.storage.reconcile_claim, claim)
                raise
        if delivery is not None:
            await asyncio.to_thread(self._dispatch, *delivery)
        return json.dumps(response, ensure_ascii=False)

    async def _run_report(self, summary: str, commit: str, test_output: str):
        summary = summary.strip()
        blocked_reason = None
        if summary.startswith(_BLOCKED_PREFIX):
            blocked_reason = summary[len(_BLOCKED_PREFIX):].strip()[:500]
        return await self._round(commit, blocked_reason, summary, test_output)

    def flush_notifications(self) -> None:
        url = self.cfg.notify_url
        if url:
            for delivery_id in self.storage.pending_notifications(self._destination_digest(url)):
                self._dispatch(delivery_id, url)

    @staticmethod
    def _destination_digest(url: str) -> str:
        return hashlib.sha256(url.encode()).hexdigest()

    def _dispatch(self, delivery_id: str, url: str, live_payload: dict[str, str] | None = None) -> None:
        try:
            stored = self.storage.claim_notification(delivery_id, self._destination_digest(url))
            if stored is not None:
                delivered = self._notify(live_payload if live_payload is not None else stored, delivery_id, url)
                self.storage.finish_notification(delivery_id, delivered)
        except StorageError:
            log.warning("notification state could not be confirmed")

    async def _round(self, commit: str, blocked_reason: str | None, summary: str,
                     test_output: str, *, claim: ExecutionClaim | None = None,
                     selection: TaskSelection | None = None):
        cfg = self.cfg
        ctx = await asyncio.to_thread(self.storage.next_round)
        stop = self.stop_exists()

        result: VerifyResult | None = None
        evidence = None
        manifest = None
        if rules.needs_verification(
            stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
            blocked_reason=blocked_reason,
        ):
            task = None
            if selection is not None:
                manifest = await asyncio.to_thread(self.storage.approved_manifest, 1)
                if manifest is None:
                    raise ManifestError("workflow has no approved task manifest")
                task = await asyncio.to_thread(self.verifier.validate_task_commit, manifest, selection, commit)
            result = await asyncio.to_thread(self.verifier.verify, commit)
            if (task is not None and manifest is not None and result.status == "pass" and
                    result.phase == "test" and result.exit_code == 0 and not result.timed_out and
                    result.resolved_commit == commit and self._history_oid(commit) == commit):
                evidence = TaskEvidence(manifest.revision, manifest.digest, task.task_id, task.revision,
                                        commit, self.verifier.coverage_profile())

        d = rules.decide(
            stop=stop, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
            max_same_error=cfg.max_same_error, result=result,
            prev_signature=ctx.prev_signature, prev_same_count=ctx.prev_same_count,
            blocked_reason=blocked_reason,
        )
        coverage_scope = None
        coverage_status = "unknown"
        missing = None
        if d.rule == "all_done" and claim is not None:
            try:
                if manifest is None:
                    manifest = await asyncio.to_thread(self.storage.approved_manifest, 1)
                if manifest is not None:
                    if (result is None or result.resolved_commit != commit or result.phase != "test" or
                            result.exit_code != 0 or result.timed_out):
                        raise ManifestError("completion requires a canonical SHA and test PASS")
                    missing = await asyncio.to_thread(self._missing_coverage, manifest, commit, evidence)
                    coverage_status = "gap" if missing else "complete"
                    if cfg.coverage_mode == "enforce":
                        coverage_scope = (manifest.revision, manifest.digest)
            except ManifestError:
                coverage_status = "invalid"

            if cfg.coverage_mode == "enforce":
                if coverage_status == "gap":
                    d = replace(d, verdict="continue", rule="coverage_gap",
                                assessment="Missing PASS evidence for: " + ", ".join(missing),
                                next_instruction="Report the original completion commit for each missing task.")
                elif coverage_status != "complete":
                    d = replace(d, verdict="blocked", rule="coverage_invalid",
                                assessment="Cannot establish coverage for the approved manifest and commit.",
                                next_instruction=rules.HALT_INSTRUCTION)
        hard_decision = d
        metadata = {"source": "hard_rule"}
        round_token = None
        tasks_md = (result.tasks_md or "") if result else ""
        use_provider = cfg.decision_mode != "internal_llm" or cfg.llm_url or cfg.llm_key
        if d.verdict == "continue" and d.rule != "coverage_gap" and result and use_provider:
            context = None
            if cfg.decision_mode != "internal_llm":
                context = await self._verified_decision_context(commit, result, d.rule, manifest, selection)
            if not tasks_md and cfg.decision_mode == "internal_llm" and (claim is None or cfg.coverage_mode != "enforce"):
                tasks_md = llm.project_text(cfg.repo_path, "TASKS.md")
            if cfg.decision_mode == "external_mcp":
                d, metadata = await self._external_review(d, claim, context, evidence)
            else:
                round_token = uuid4().hex
                d, metadata = await self._refine(
                    d, result, summary, test_output, tasks_md, round_token, claim.request_id if claim else None,
                    context, evidence,
                )
            if context is not None and context.manifest_revision is not None and context.manifest_digest is not None:
                coverage_scope = (context.manifest_revision, context.manifest_digest)
        if not stop and self.stop_exists():
            d = rules.decide(
                stop=True, blocked_reason=None, round_no=ctx.round_no, max_rounds=cfg.max_rounds,
                max_same_error=cfg.max_same_error, result=None,
                prev_signature=ctx.prev_signature, prev_same_count=ctx.prev_same_count,
            )
            metadata = {"source": "hard_rule"}
            evidence = None
            coverage_scope = None
        response = {
            "verdict": d.verdict, "assessment": d.assessment, "next_instruction": d.next_instruction,
        }
        if d.rule == "self_reported":
            response.update(rule=d.rule, source="hard_rule")
        if d.rule == "human_po_required" and claim is not None:
            response.update(rule=d.rule, source=metadata["source"])
        for key in ("assessment", "next_instruction"):
            response[key] = self._hide_llm_key(response[key])
        record = self._history_record(ctx, commit, result, d, metadata)
        if claim is not None:
            record["coverage_status"] = coverage_status
            if missing is not None:
                record["coverage_missing_count"] = len(missing)
            if manifest is not None:
                record["coverage_manifest_revision"] = manifest.revision
            if d.rule == "self_reported":
                response["assessment"] = "Client reported a blocker."
            elif metadata["source"] == "llm":
                if d.verdict == "blocked":
                    response["assessment"] = "Review blocked the request."
                    response["next_instruction"] = rules.HALT_INSTRUCTION
                else:
                    response["assessment"] = hard_decision.assessment
                    response["next_instruction"] = hard_decision.next_instruction
            for key in ("assessment", "next_instruction"):
                response[key] = llm.mask(response[key], cfg)
        notice = None
        live_payload = None
        if cfg.notify_url and d.verdict in {"blocked", "done"}:
            if not tasks_md:
                tasks_md = llm.project_text(cfg.repo_path, "TASKS.md")
            task = rules.next_task(tasks_md)
            live_payload = {
                **{key: value for key, value in response.items() if key != "next_instruction"},
                "assessment": llm.mask(response["assessment"], cfg)[:500],
                "task": llm.mask(task.text, cfg)[:200] if task else "",
                "commit": self._hide_llm_key(commit) if COMMIT_RE.fullmatch(commit) else "",
            }
            durable_payload = {
                **live_payload,
                "task": "",
                "commit": (self._history_oid(commit) or "") if COMMIT_RE.fullmatch(commit) else "",
            }
            if d.rule == "self_reported":
                durable_payload["assessment"] = "Client reported a blocker."
            elif metadata["source"] == "llm":
                durable_payload["assessment"] = "Review blocked the request."
            notice = (self._destination_digest(cfg.notify_url), durable_payload)
        if claim is not None and result is not None and d.rule != "stop":
            diagnostic = result.report_diagnostic(lambda text: llm.mask(text, cfg) == text)
            if diagnostic is not None:
                response["verification"] = diagnostic
        write_id = await asyncio.to_thread(
            self.storage.finalize, ctx, d.last_signature, d.same_count, record,
            request_id=claim.request_id if claim else None, response=response if claim else None,
            claim=claim, notification=notice, evidence=evidence, coverage_scope=coverage_scope,
            round_token=round_token,
        )
        return response, (write_id, cfg.notify_url, live_payload) if notice is not None else None

    def _missing_coverage(self, manifest: TaskManifest, commit: str, evidence: TaskEvidence | None) -> list[str]:
        markers = self.verifier.coverage_snapshot(manifest, commit)
        required = {(task.task_id, task.revision) for task in manifest.tasks if task.required}
        profile = self.verifier.coverage_profile()
        if evidence is not None:
            required.discard((evidence.task_id, evidence.task_revision))
        for task_id, revision, sha in self.storage.evidence_commits(1, manifest.revision, profile):
            marker = (task_id, revision)
            if marker in required and marker in markers and self.verifier.marker_on_lineage(sha, commit, marker):
                required.remove(marker)
        return sorted(task_id for task_id, _ in required)

    def _hide_llm_key(self, text: str) -> str:
        return text.replace(self.cfg.llm_key, "[REDACTED]") if self.cfg.llm_key else text

    async def _verified_decision_context(self, commit, result, hard_rule, manifest, selection) -> DecisionContext | None:
        sha = result.resolved_commit
        if (not self.cfg.decision_scope or not sha or not FULL_OID.fullmatch(sha) or
                not COMMIT_RE.fullmatch(commit) or not sha.startswith(commit) or self._history_oid(sha) is None):
            return None
        if manifest is None:
            manifest = await asyncio.to_thread(self.storage.approved_manifest, 1)
        if manifest is not None and selection is None:
            try:
                await asyncio.to_thread(self.verifier.coverage_snapshot, manifest, sha)
            except ManifestError:
                return None
        diagnostic = result.diagnostic()
        return DecisionContext(self.cfg.decision_scope, sha, hard_rule, diagnostic["status"],
                               diagnostic["phase"], diagnostic["exit_code"], diagnostic["timed_out"],
                               diagnostic["code"], manifest.revision if manifest else None,
                               manifest.digest if manifest else None, selection.task_id if selection else None)

    async def _apply_delegation(self, decision, action: str, context: DecisionContext,
                                evidence: TaskEvidence | None):
        ready = False
        if action == "advance_phase" and context.verifier_status == "pass" and context.manifest_digest is not None:
            manifest = await asyncio.to_thread(self.storage.approved_manifest, 1)
            if manifest is not None and manifest.digest == context.manifest_digest:
                try:
                    missing = await asyncio.to_thread(self._missing_coverage, manifest, context.commit_sha, evidence)
                    ready = not missing
                except ManifestError:
                    pass
        return rules.apply_delegation(decision, action, phase_ready=ready)

    async def _external_review(self, decision, claim: ExecutionClaim | None, context: DecisionContext | None,
                               evidence: TaskEvidence | None):
        fallback = {"source": "hard_rule_fallback", "fallback_reason": "provider_unavailable"}
        if claim is None or context is None or not self.cfg.decision_review_token:
            return decision, fallback
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.cfg.decision_wait_sec
        decision_id = await asyncio.to_thread(
            self.storage.enqueue_decision, 1, claim.request_id, "external_mcp",
            self.cfg.decision_wait_sec * 1000, request_id=claim.request_id, context=context,
        )
        while loop.time() < deadline and not self.stop_exists():
            pending = await asyncio.to_thread(self.storage.decision_status, 1, decision_id)
            if pending is None or pending["state"] in {"expired", "ambiguous"}:
                break
            if pending["state"] == "decided":
                applied = await self._apply_delegation(decision, pending["action"], context, evidence)
                if applied is not None:
                    return applied, {"source": "external_mcp"}
                return decision, {**fallback, "fallback_reason": "delegation_rejected"}
            await asyncio.sleep(0.1)
        await asyncio.to_thread(self.storage.expire_decision, 1, decision_id)
        return decision, {**fallback, "fallback_reason": "timeout"}

    async def _refine(self, decision, result, summary, test_output, tasks_md, round_token, request_id,
                      context: DecisionContext | None, evidence: TaskEvidence | None):
        cfg = self.cfg
        metadata = {"source": "hard_rule_fallback"}
        usage = {}
        retry_parent = None
        try:
            provider = self.decision_provider if cfg.decision_mode == self._injected_mode else None
            if provider is None:
                provider = select_provider(cfg.decision_mode)
            if provider is None:
                raise llm.LLMError("provider_unavailable")
            if cfg.decision_mode == "external_api" and not (
                cfg.decision_api_url and cfg.decision_api_key and cfg.decision_api_model and context is not None
            ):
                raise llm.LLMError("provider_unavailable")
            if cfg.decision_mode == "internal_llm" and (not cfg.llm_url or not cfg.llm_key):
                raise llm.LLMError("llm_config")
            if cfg.decision_mode == "external_api":
                prompt = llm.delegate_messages(context)
            else:
                recent = await asyncio.to_thread(self.storage.recent)
                prompt = llm.messages(cfg, summary, test_output, result, recent, tasks_md)
            for attempt in (1, 2):
                attempt_id = await asyncio.to_thread(
                    self.storage.reserve_llm_attempt, cfg.daily_strong_budget, round_token, request_id,
                    attempt, retry_parent,
                    "strong" if cfg.decision_mode == "internal_llm" and cfg.llm_model_strong == "strong" else "unknown",
                    "r7-delegate-1" if context else llm.PROMPT_VERSION, rules.FILTER_VERSION,
                )
                if attempt_id is None:
                    raise llm.LLMError("daily_strong_budget")
                await asyncio.to_thread(self.storage.dispatch_llm_attempt, attempt_id)
                started = time.monotonic()
                try:
                    reply = await asyncio.wait_for(provider.propose(cfg, prompt), llm.TIMEOUT)
                except (llm.LLMError, TimeoutError, OSError) as exc:
                    reason = str(exc) if isinstance(exc, llm.LLMError) else (
                        "timeout" if isinstance(exc, TimeoutError) else "local_io"
                    )
                    await asyncio.to_thread(
                        self.storage.finish_llm_attempt, attempt_id,
                        "timeout" if reason == "timeout" else "transport_error",
                        int((time.monotonic() - started) * 1000), {},
                        reason if reason in {"timeout", "http_error", "network_error", "local_io"} else None,
                    )
                    raise
                latency = int((time.monotonic() - started) * 1000)
                for key, value in reply.usage.items():
                    usage[key] = usage.get(key, 0) + value
                if usage:
                    metadata["usage"] = usage
                fields = llm.decode_object(reply.text)
                if cfg.decision_mode == "external_api" and fields is not None:
                    assert context is not None
                    applied = None
                    action = fields.get("action")
                    if (set(fields) == {"action", "context_digest"} and isinstance(action, str) and
                            action in rules.DELEGATE_ACTIONS and fields["context_digest"] == context.digest()):
                        applied = await self._apply_delegation(decision, action, context, evidence)
                    if applied is None:
                        await asyncio.to_thread(
                            self.storage.finish_llm_attempt, attempt_id, "safety_rejected",
                            latency, reply.usage, "delegation_rejected",
                        )
                        return decision, {**metadata, "fallback_reason": "delegation_rejected"}
                    await asyncio.to_thread(self.storage.finish_llm_attempt, attempt_id, "success",
                                            latency, reply.usage)
                    return applied, {**metadata, "source": "external_api"}
                proposal = llm.validate_proposal(fields)
                if proposal is not None:
                    break
                await asyncio.to_thread(self.storage.finish_llm_attempt, attempt_id, "invalid_schema", latency,
                                        reply.usage)
                if attempt == 2:
                    raise llm.LLMError("invalid_json")
                retry_parent = attempt_id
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
        category = "verdict_not_allowed" if verdict == "done" else rules.llm_rejection_category(instruction)
        if category is not None:
            metadata["fallback_reason"] = "rejected_verdict" if verdict == "done" else "unsafe_instruction"
            metadata["llm_verdict"] = verdict
            metadata["overruled_by"] = decision.rule
            await asyncio.to_thread(self.storage.finish_llm_attempt, attempt_id, "safety_rejected",
                                    latency, reply.usage, category)
            return decision, metadata
        if verdict == "blocked":
            instruction = rules.HALT_INSTRUCTION
        elif not instruction or (result.status != "pass" and not rules.addresses_failure(instruction, result)):
            instruction = decision.next_instruction
            metadata["fallback_reason"] = "irrelevant_or_empty_instruction"
        else:
            instruction = llm.mask(instruction, cfg)[:1500]
        category = "irrelevant_or_empty" if metadata.get("fallback_reason") else None
        await asyncio.to_thread(self.storage.finish_llm_attempt, attempt_id, "success", latency, reply.usage, category)
        metadata["source"] = "llm"
        return replace(decision, verdict=verdict, next_instruction=instruction,
                       assessment=llm.mask(assessment, cfg)[:1500] or decision.assessment), metadata

    def _notify(self, response: dict[str, str], delivery_id: str, url: str) -> bool:
        try:
            request = Request(
                url,
                data=json.dumps(response, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Idempotency-Key": delivery_id},
                method="POST",
            )
            with urlopen(request, timeout=5):
                return True
        except (OSError, ValueError, HTTPException):
            log.warning("không gửi được thông báo qua NOTIFY_URL")
            return False

    def _history_record(self, ctx, commit, result, d, metadata) -> dict:
        if result is None:
            ver = {"status": "skipped"}
        else:
            diagnostic = result.diagnostic()
            ver = {
                "status": diagnostic["status"], "phase": diagnostic["phase"], "exit_code": diagnostic["exit_code"],
                "timed_out": diagnostic["timed_out"], "signature": result.signature,
                "duration_sec": result.duration_sec,
                "resolved_commit": self._history_oid(result.resolved_commit),
            }
        return {
            "ts": utc_now(), "session": ctx.session, "round": ctx.round_no,
            "commit": self._history_oid(commit),
            "verifier": ver, "verdict": d.verdict, "rule": d.rule, **metadata,
        }

    def _history_oid(self, value):
        if value and not any(secret and secret in value for secret in
                             (self.cfg.llm_key, self.cfg.token, self.cfg.notify_url, self.cfg.decision_api_key,
                              self.cfg.decision_review_token)):
            return value
        return None
