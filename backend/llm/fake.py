"""Deterministic LLM for unit tests. `responder(system, user) -> str | dict | Exception`."""
from __future__ import annotations

import json
from typing import Callable

from backend.llm.base import LLMError, LLMResult


class FakeLLM:
    provider = "fake"
    model = "fake-1"

    def __init__(self, responder: Callable[[str, str], object] | str | dict):
        self.responder = responder if callable(responder) else (lambda s, u: responder)
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system: str, user: str) -> LLMResult:
        self.calls.append((system, user))
        out = self.responder(system, user)
        if isinstance(out, Exception):
            raise out
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return LLMResult(text, self.provider, self.model, 1.0, {"total_tokens": 0})


class DownLLM(FakeLLM):
    def __init__(self, code="unavailable"):
        super().__init__(lambda s, u: LLMError(code, "LLM service is unreachable"))
