from __future__ import annotations

from backend.llm.base import LLMClient, LLMError
from backend.llm.openai_compat import OpenAICompatClient
from config import Settings, get_settings


def make_llm(settings: Settings | None = None) -> LLMClient:
    s = settings or get_settings()
    if s.LLM_PROVIDER == "xai":
        return OpenAICompatClient("xai", s.XAI_API_KEY.get_secret_value(), s.XAI_BASE_URL, s.XAI_MODEL,
                                  s.LLM_TIMEOUT_SECONDS, s.LLM_MAX_OUTPUT_TOKENS)
    if s.LLM_PROVIDER == "openai":
        return OpenAICompatClient("openai", s.OPENAI_API_KEY.get_secret_value(), s.OPENAI_BASE_URL,
                                  s.OPENAI_MODEL, s.LLM_TIMEOUT_SECONDS, s.LLM_MAX_OUTPUT_TOKENS)
    raise LLMError("not_configured", f"unknown LLM provider {s.LLM_PROVIDER}")
