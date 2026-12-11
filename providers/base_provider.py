"""Base interface and shared data structures for AI model providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class ProviderError(RuntimeError):
    """Raised when an AI provider call fails or returns invalid output."""


@dataclass
class ProviderResult:
    """Structured result returned by an AI provider."""
    provider: str
    model: str
    raw_text: str
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass
class ProviderCallLog:
    """Telemetry record for a single provider execution attempt."""
    task_name: str
    provider: str
    model: str
    attempt: int
    status: str  # "success" | "failed" | "fallback_success"
    latency_ms: float
    prompt_version: str
    error_message: str = ""


class BaseProvider(ABC):
    """Abstract base class for LLM inference providers."""

    name: str = "base"

    @abstractmethod
    def verify_model(self) -> tuple[bool, str]:
        """Verify that the provider is reachable and the configured model exists."""

    @abstractmethod
    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.1,
    ) -> ProviderResult:
        """Execute a completion request expecting JSON text in response."""

    def get_model_name(self) -> str:
        """Return configured model identifier."""
        return getattr(self, "model", "unknown")


def sanitize_error_text(text: str) -> str:
    """Redact anything resembling API keys or bearer tokens from error strings."""
    if not text:
        return ""
    import re
    redacted = re.sub(r"gsk_[A-Za-z0-9_\-]+", "gsk_***REDACTED***", str(text))
    redacted = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]+", "Bearer ***REDACTED***", redacted)
    return redacted
