"""Groq Cloud API inference provider (respects quotas, never rotates keys)."""
from __future__ import annotations

import time
import requests

from .base_provider import BaseProvider, ProviderError, ProviderResult, sanitize_error_text


class GroqProvider(BaseProvider):
    """Inference provider for Groq OpenAI-compatible API."""

    name = "groq"
    API_BASE = "https://api.groq.com/openai/v1"

    def __init__(
        self,
        api_key: str,
        model: str = "llama-3.3-70b-versatile",
        timeout_seconds: int = 45,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.timeout_seconds = timeout_seconds

    def _is_configured(self) -> bool:
        return bool(self.api_key and self.api_key != "your_groq_api_key_here")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def verify_model(self) -> tuple[bool, str]:
        """Verify Groq API key connectivity and check that the configured model exists."""
        if not self._is_configured():
            return False, "Groq API key is not configured in .env."
        try:
            resp = requests.get(
                f"{self.API_BASE}/models",
                headers=self._headers(),
                timeout=10,
            )
            resp.raise_for_status()
            model_ids = [m.get("id", "") for m in resp.json().get("data", [])]
            if self.model in model_ids:
                return True, f"Groq model '{self.model}' verified."
            return False, f"Groq model '{self.model}' not in available models ({len(model_ids)} listed)."
        except Exception as exc:
            return False, f"Groq verification failed: {sanitize_error_text(str(exc))}"

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
    ) -> ProviderResult:
        """Call Groq /chat/completions with JSON response_format."""
        if not self._is_configured():
            raise ProviderError("Groq API key is not configured.")

        start = time.perf_counter()
        payload = {
            "model": self.model,
            "temperature": temperature,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = requests.post(
                f"{self.API_BASE}/chat/completions",
                headers=self._headers(),
                json=payload,
                timeout=self.timeout_seconds,
            )
            if resp.status_code == 429:
                retry_after = resp.headers.get("retry-after", "unknown")
                raise ProviderError(f"Groq rate limit hit (429, retry-after={retry_after}).")
            resp.raise_for_status()
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                raise ProviderError("Groq returned empty choices.")
            content = ((choices[0].get("message") or {}).get("content")) or ""
            if not content:
                raise ProviderError("Groq returned empty message content.")
            usage = data.get("usage") or {}
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return ProviderResult(
                provider=self.name,
                model=self.model,
                raw_text=content,
                latency_ms=latency_ms,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
            )
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"Groq call failed: {sanitize_error_text(str(exc))}") from exc
