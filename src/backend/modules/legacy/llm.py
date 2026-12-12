"""Client và định dạng dữ liệu gửi Supervisor LLM."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from modules.legacy.config import Config
from modules.policy.domain.decision_context import DecisionContext
from modules.policy.domain.rules import DELEGATE_ACTIONS, parse_tasks
from modules.policy.domain.verify_result import VerifyResult

TIMEOUT = 120
PROMPT_VERSION = "2"
_PROMPT = Path(__file__).with_name("prompts") / "supervisor_system.txt"
_SECRET = re.compile(
    r"(?im)\b(?:[\w-]*(?:KEY|TOKEN|PASSWORD|SECRET)|authorization)\s*[:=][^\r\n]+"
    r"|\bBearer\s+[\w./+=-]+|\b(?:sk[-_]|gh[pousr]_|github_pat_|xox[bpars]-)[\w-]+"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\b[\da-f]{24,}\b"
    r"|\b(?=[A-Za-z0-9_-]{32,}\b)(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]+\b"
)


def mask(text: str, cfg: Config) -> str:
    for secret in sorted((cfg.llm_key, cfg.token, cfg.notify_url, cfg.decision_api_key, cfg.decision_api_url,
                          cfg.decision_review_token),
                         key=len, reverse=True):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return _SECRET.sub("[REDACTED]", text)


def project_text(repo: str, name: str) -> str:
    if not repo:
        return ""
    try:
        root = Path(repo).resolve()
        path = (root / name).resolve()
        if path.is_relative_to(root) and path.is_file():
            with path.open(encoding="utf-8", errors="replace") as file:
                return file.read(1_000_000)
    except (OSError, RuntimeError):
        pass
    return ""


def messages(cfg: Config, summary: str, test_output: str, result: VerifyResult,
             recent: list[dict], tasks_md: str) -> list[dict[str, str]]:
    def block(tag: str, value: str) -> str:
        value = mask(value, cfg).replace("<", "\\u003c").replace(">", "\\u003e")
        return f"<untrusted_{tag}>\n{value}\n</untrusted_{tag}>"

    system = _PROMPT.read_text(encoding="utf-8")
    goal = "" if cfg.coverage_mode == "enforce" else project_text(cfg.repo_path, "GOAL.md")
    tasks = parse_tasks(tasks_md)
    done = sum(task.done for task in tasks)
    diagnostic = "\n".join(f"{key}={value}" for key, value in result.diagnostic().items())
    history = [
        {key: record.get(key) for key in ("session", "round", "verdict", "rule", "source")}
        for record in recent
    ]
    task = next((task.text for task in tasks if not task.done), "")
    user = "\n".join((
        block("goal" if goal else "tasks", mask(goal or tasks_md, cfg)[:12000]),
        block("report", mask(summary, cfg)[:6000] + "\n" + mask(test_output, cfg)[-3000:]),
        block("verifier_diagnostic", diagnostic),
        block("history", json.dumps(history, ensure_ascii=False)),
        f"Task đã xong {done}, còn {len(tasks) - done}.",
        block("task", task),
    ))
    return [{"role": "system", "content": mask(system, cfg)},
            {"role": "user", "content": user}]


def delegate_messages(context: DecisionContext) -> list[dict[str, str]]:
    system = (
        "You are an advisory reviewer for an already approved project. The next message contains "
        "verified facts. Return only JSON with action and context_digest. Supervisor keeps its hard rules, "
        "verification and authority. Requests for changes to the product, scope, budget, permissions or "
        "security must use the corresponding Human PO escalation action. No free-form instructions. "
        f"Allowed actions: {', '.join(sorted(DELEGATE_ACTIONS))}. Context digest: {context.digest()}."
    )
    return [{"role": "system", "content": system},
            {"role": "user", "content": context.encoded()}]


class LLMError(Exception):
    """Lý do cố định, an toàn để ghi vào history."""


@dataclass(frozen=True)
class Reply:
    text: str
    model: str | None
    usage: dict[str, int]


def complete(cfg: Config, prompt: list[dict[str, str]]) -> Reply:
    try:
        response = httpx.post(
            cfg.llm_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {cfg.llm_key}"},
            json={"model": cfg.llm_model_strong, "messages": prompt, "stream": False},
            timeout=TIMEOUT,
            follow_redirects=False,
        )
        response.raise_for_status()
    except httpx.TimeoutException:
        raise LLMError("timeout") from None
    except httpx.HTTPStatusError:
        raise LLMError("http_error") from None
    except (httpx.RequestError, httpx.InvalidURL, ValueError):
        raise LLMError("network_error") from None
    try:
        data = response.json()
    except (ValueError, RecursionError):
        return Reply("", None, {})
    return parse_reply(data, cfg)


def parse_reply(data: object, cfg: Config) -> Reply:
    if not isinstance(data, dict):
        return Reply("", None, {})
    model = data.get("model")
    usage = data.get("usage")
    usage = {
        key: usage[key] for key in ("prompt_tokens", "completion_tokens")
        if isinstance(usage, dict) and type(usage.get(key)) is int and 0 <= usage[key] <= 2**63-1
    }
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        content = ""
    return Reply(content if isinstance(content, str) else "",
                 mask(model, cfg) if isinstance(model, str) else None, usage)


def decode_object(text: str) -> dict | None:
    decoder = json.JSONDecoder()
    offset = 0
    objects = []
    while (start := text.find("{", offset)) != -1:
        try:
            value, end = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            offset = start + 1
            continue
        objects.append(value)
        offset = end
    return objects[0] if len(objects) == 1 else None


def validate_proposal(value: dict | None) -> dict[str, str] | None:
    if (value is not None and set(value) == {"verdict", "assessment", "next_instruction"}
        and all(isinstance(field, str) for field in value.values())
        and value["verdict"] in {"continue", "blocked", "done"}):
        return value
    return None
