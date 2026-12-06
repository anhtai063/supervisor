"""Provider boundary for advisory decisions. The engine owns finalization."""

from __future__ import annotations

import asyncio
from typing import Protocol

import llm
from config import Config


class DecisionProvider(Protocol):
    async def propose(self, config: Config, prompt: list[dict[str, str]]) -> llm.Reply:
        """Return untrusted advice and provider usage for Supervisor to validate."""
        ...


class InternalLLMProvider:
    async def propose(self, config: Config, prompt: list[dict[str, str]]) -> llm.Reply:
        return await asyncio.to_thread(llm.complete, config, prompt)


def select_provider(mode: str) -> DecisionProvider | None:
    if mode == "internal_llm":
        return InternalLLMProvider()
    return None
