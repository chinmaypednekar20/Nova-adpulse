"""Local Ollama inference provider."""
from __future__ import annotations

import time
import requests

from .base_provider import BaseProvider, ProviderError, ProviderResult, sanitize_error_text


class OllamaProvider(BaseProvider):
    """Inference provider for local Ollama API."""

    name = "ollama"

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "gpt-oss:20b",
        timeout_seconds: int = 90,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def verify_model(self) -> tuple[bool, str]:
        """Check Ollama daemon availability and confirm configured model is pulled."""
        try:
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            resp.raise_for_status()
            models = [m.get("name", "") for m in resp.json().get("models", [])]
            if self.model in models or any(m.split(":")[0] == self.model for m in models):
                return True, f"Ollama model '{self.model}' verified."
            return False, f"Ollama model '{self.model}' not found. Available: {models}"
        except Exception as exc:
            return False, f"Ollama unavailable: {sanitize_error_text(str(exc))}"

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
    ) -> ProviderResult:
        """Call Ollama /api/chat with format='json'."""
        start = time.perf_counter()
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": temperature},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            resp = requests.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json()
            content = (data.get("message") or {}).get("content", "")
            if not content:
                raise ProviderError("Ollama returned empty message content.")
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return ProviderResult(
                provider=self.name,
                model=self.model,
                raw_text=content,
                latency_ms=latency_ms,
                prompt_tokens=data.get("prompt_eval_count"),
                completion_tokens=data.get("eval_count"),
            )
        except Exception as exc:
            raise ProviderError(f"Ollama call failed: {sanitize_error_text(str(exc))}") from exc
