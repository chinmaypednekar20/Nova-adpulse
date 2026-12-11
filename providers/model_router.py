"""Configurable Model Router with retries, exponential backoff, JSON repair, and fallback."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable, TypeVar

from config.settings import Settings
from .base_provider import BaseProvider, ProviderCallLog, ProviderError, sanitize_error_text
from .groq_provider import GroqProvider
from .ollama_provider import OllamaProvider

logger = logging.getLogger(__name__)
T = TypeVar("T")


def repair_and_parse_json(raw_text: str) -> dict[str, Any]:
    """Attempt controlled parsing and repair of LLM JSON output."""
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty response text cannot be parsed as JSON.")

    # 1. Direct parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Strip markdown code fences
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if fence_match:
        candidate = fence_match.group(1).strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            text = candidate

    # 3. Extract outermost JSON object
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1]
        # Remove trailing commas before } or ]
        candidate_clean = re.sub(r",\s*([}\]])", r"\1", candidate)
        parsed = json.loads(candidate_clean)
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Unable to extract valid JSON object from model output.")


class ModelRouter:
    """Routes structured JSON inference across configured providers with retries and fallback."""

    def __init__(
        self,
        settings: Settings,
        providers: dict[str, BaseProvider] | None = None,
    ) -> None:
        self.settings = settings
        self.providers: dict[str, BaseProvider] = providers or {
            "ollama": OllamaProvider(
                base_url=settings.ollama_base_url,
                model=settings.ollama_model,
                timeout_seconds=settings.ollama_timeout_seconds,
            ),
            "groq": GroqProvider(
                api_key=settings.groq_api_key,
                model=settings.groq_model,
                timeout_seconds=settings.groq_timeout_seconds,
            ),
        }
        self.call_logs: list[ProviderCallLog] = []
        self.provider_health: dict[str, tuple[bool, str]] = {}

    def verify_available_providers(self) -> dict[str, tuple[bool, str]]:
        """Verify configured providers and models before execution."""
        order = []
        for name in (self.settings.primary_provider, self.settings.fallback_provider):
            if name and name in self.providers and name not in order:
                order.append(name)
        for name in order:
            ok, msg = self.providers[name].verify_model()
            self.provider_health[name] = (ok, msg)
            logger.info("Provider health [%s]: ok=%s | %s", name, ok, msg)
        return self.provider_health

    def _ordered_providers(self) -> list[BaseProvider]:
        ordered: list[BaseProvider] = []
        for name in (self.settings.primary_provider, self.settings.fallback_provider):
            if name and name in self.providers:
                prov = self.providers[name]
                if prov not in ordered:
                    ordered.append(prov)
        return ordered

    def generate_structured(
        self,
        task_name: str,
        system_prompt: str,
        user_prompt: str,
        prompt_version: str,
        validator: Callable[[dict[str, Any]], T],
    ) -> tuple[T, str, str]:
        """
        Execute structured JSON inference with retries, controlled repair, validation,
        and fallback to secondary provider.
        Returns: (validated_output, provider_used, model_used)
        """
        providers = self._ordered_providers()
        if not providers:
            raise ProviderError("No permitted AI providers configured.")

        errors: list[str] = []
        for idx, provider in enumerate(providers):
            health = self.provider_health.get(provider.name)
            if health is not None and not health[0]:
                msg = f"Skipping unavailable provider '{provider.name}': {health[1]}"
                logger.warning(msg)
                errors.append(msg)
                continue

            max_attempts = 1 + max(0, self.settings.ai_max_retries)
            for attempt in range(1, max_attempts + 1):
                start = time.perf_counter()
                try:
                    res = provider.generate_json(
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        temperature=self.settings.ai_temperature,
                    )
                    parsed = repair_and_parse_json(res.raw_text)
                    validated = validator(parsed)
                    status = "success" if idx == 0 else "fallback_success"
                    self.call_logs.append(
                        ProviderCallLog(
                            task_name=task_name,
                            provider=res.provider,
                            model=res.model,
                            attempt=attempt,
                            status=status,
                            latency_ms=res.latency_ms,
                            prompt_version=prompt_version,
                        )
                    )
                    logger.info(
                        "AI task='%s' provider='%s' model='%s' latency=%.1fms status=%s",
                        task_name,
                        res.provider,
                        res.model,
                        res.latency_ms,
                        status,
                    )
                    return validated, res.provider, res.model
                except Exception as exc:
                    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
                    clean_err = sanitize_error_text(str(exc))
                    errors.append(f"{provider.name}[attempt {attempt}]: {clean_err}")
                    self.call_logs.append(
                        ProviderCallLog(
                            task_name=task_name,
                            provider=provider.name,
                            model=provider.get_model_name(),
                            attempt=attempt,
                            status="failed",
                            latency_ms=elapsed_ms,
                            prompt_version=prompt_version,
                            error_message=clean_err,
                        )
                    )
                    logger.warning(
                        "AI failure task='%s' provider='%s' attempt=%d/%d latency=%.1fms err=%s",
                        task_name,
                        provider.name,
                        attempt,
                        max_attempts,
                        elapsed_ms,
                        clean_err,
                    )
                    if attempt < max_attempts:
                        backoff = self.settings.ai_retry_base_seconds * (2 ** (attempt - 1))
                        time.sleep(backoff)

        raise ProviderError("All permitted AI providers failed: " + " | ".join(errors))

    def failure_count(self) -> int:
        return sum(1 for log in self.call_logs if log.status == "failed")
