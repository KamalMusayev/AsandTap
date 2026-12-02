"""Provider-neutral LLM interface. Orchestration code depends only on this."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class LLMError(RuntimeError):
    """code: not_configured | unavailable | timeout | auth | bad_response. Message never contains secrets."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    latency_ms: float
    usage: dict = field(default_factory=dict)


class LLMClient(Protocol):
    provider: str
    model: str

    def complete_json(self, system: str, user: str) -> LLMResult:
        """Return the raw model text (expected to be one JSON object)."""
