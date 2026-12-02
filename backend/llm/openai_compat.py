"""OpenAI-compatible chat client (works for xAI Grok and OpenAI)."""
from __future__ import annotations

import logging
import time

from backend.llm.base import LLMError, LLMResult

logger = logging.getLogger(__name__)
_TLS_READY = False


def _use_system_trust_store() -> None:
    """Corporate proxies re-sign TLS; use the OS trust store when truststore is available."""
    global _TLS_READY
    if _TLS_READY:
        return
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:  # optional
        pass
    _TLS_READY = True


class OpenAICompatClient:
    def __init__(self, provider: str, api_key: str, base_url: str, model: str, timeout: float = 120.0,
                 max_output_tokens: int = 8000):
        if not api_key:
            raise LLMError("not_configured", f"{provider} API key is not configured")
        _use_system_trust_store()
        from openai import OpenAI
        self.provider, self.model = provider, model
        self.max_output_tokens = max_output_tokens
        self._client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=1)

    def complete_json(self, system: str, user: str) -> LLMResult:
        import openai
        t0 = time.perf_counter()
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            try:
                r = self._client.chat.completions.create(
                    model=self.model, messages=messages, max_tokens=self.max_output_tokens,
                    response_format={"type": "json_object"})
            except openai.BadRequestError:  # endpoint without JSON mode: rely on the prompt
                r = self._client.chat.completions.create(model=self.model, messages=messages,
                                                         max_tokens=self.max_output_tokens)
        except openai.APITimeoutError as e:
            raise LLMError("timeout", "LLM request timed out") from e
        except (openai.AuthenticationError, openai.PermissionDeniedError) as e:
            raise LLMError("auth", "LLM credentials were rejected") from e
        except openai.APIConnectionError as e:
            raise LLMError("unavailable", "LLM service is unreachable") from e
        except openai.APIError as e:
            logger.warning("LLM API error: %s", type(e).__name__)
            raise LLMError("unavailable", f"LLM service error ({type(e).__name__})") from e
        text = (r.choices[0].message.content or "") if r.choices else ""
        if not text.strip():
            raise LLMError("bad_response", "LLM returned an empty response")
        u = r.usage
        usage = {"prompt_tokens": getattr(u, "prompt_tokens", None), "completion_tokens": getattr(u, "completion_tokens", None),
                 "total_tokens": getattr(u, "total_tokens", None)} if u else {}
        return LLMResult(text, self.provider, self.model, round((time.perf_counter() - t0) * 1000, 1), usage)
