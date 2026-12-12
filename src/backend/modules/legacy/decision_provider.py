"""Provider boundary for advisory decisions. The engine owns finalization."""

from __future__ import annotations

import asyncio
import json
from typing import Protocol

import httpx

from modules.legacy import llm
from modules.legacy.config import Config


class DecisionProvider(Protocol):
    async def propose(self, config: Config, prompt: list[dict[str, str]]) -> llm.Reply:
        """Return untrusted advice and provider usage for Supervisor to validate."""
        ...


class InternalLLMProvider:
    async def propose(self, config: Config, prompt: list[dict[str, str]]) -> llm.Reply:
        return await asyncio.to_thread(llm.complete, config, prompt)


class ExternalAPIProvider:
    async def propose(self, config: Config, prompt: list[dict[str, str]]) -> llm.Reply:
        body = json.dumps({"model": config.decision_api_model, "messages": prompt, "stream": False}).encode()
        if len(body) > 64 * 1024:
            raise llm.LLMError("local_io")
        try:
            async with httpx.AsyncClient(timeout=llm.TIMEOUT, follow_redirects=False, trust_env=False) as client:
                async with client.stream(
                    "POST", config.decision_api_url.rstrip("/") + "/chat/completions", content=body,
                    headers={"Authorization": f"Bearer {config.decision_api_key}", "Content-Type": "application/json"},
                ) as response:
                    response.raise_for_status()
                    content = bytearray()
                    async for chunk in response.aiter_bytes(8192):
                        content.extend(chunk)
                        if len(content) > 64 * 1024:
                            return llm.Reply("", None, {})
            return llm.parse_reply(json.loads(content), config)
        except httpx.TimeoutException:
            raise llm.LLMError("timeout") from None
        except httpx.HTTPStatusError:
            raise llm.LLMError("http_error") from None
        except (httpx.RequestError, httpx.InvalidURL):
            raise llm.LLMError("network_error") from None
        except (ValueError, RecursionError):
            return llm.Reply("", None, {})


def select_provider(mode: str) -> DecisionProvider | None:
    if mode == "internal_llm":
        return InternalLLMProvider()
    if mode == "external_api":
        return ExternalAPIProvider()
    return None
