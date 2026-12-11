"""Centralized configuration and business rule constants."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Business & Agency Constants
DAILY_VALID_LEAD_TARGET: int = 25
MAX_COST_PER_VALID_LEAD: float = 800.0
ALERT_HIGH_CPVAL_THRESHOLD: float = 1200.0
ALERT_BUDGET_OVERSPEND_RATIO: float = 1.20  # 120%
AUTO_APPROVAL_MAX_PCT: float = 5.0

VALID_LEAD_LABELS = ("Junk", "Duplicate", "Valid")
VALID_INTEREST_LABELS = ("Hot", "Warm", "Cold")
VALID_COURSES = frozenset({"MBA", "PGDM", "Executive MBA"})

# Exact dummy/test phone patterns (post +91/space/hyphen cleaning)
DUMMY_PHONES = frozenset({
    "9999999999",
    "9876543210",
    "8888888888",
    "7777777777",
    "6666666666",
})

GIBBERISH_NAMES = frozenset({
    "test",
    "test test",
    "test lead",
    "asdf",
    "hjkl",
    "qwerty",
    "abc abc",
    "abc",
    "xyz",
    "aaa",
    "demo",
    "dummy",
    "na",
    "n/a",
    "none",
})

CAMPAIGN_METADATA = {
    "Google Search – Brand": {
        "platform": "Google Ads",
        "bid_strategy": "Manual CPC",
        "daily_budget": 1500,
        "param_name": "Max CPC (₹)",
        "current_param": 25.0,
    },
    "Google Search – MBA Admissions": {
        "platform": "Google Ads",
        "bid_strategy": "Target CPA",
        "daily_budget": 5000,
        "param_name": "Target CPA (₹)",
        "current_param": 400.0,  # Latest setting from Nov 23-29 (was 600 Nov 16-22)
    },
    "Google Performance Max": {
        "platform": "Google Ads",
        "bid_strategy": "Maximize Conversions",
        "daily_budget": 4000,
        "param_name": None,
        "current_param": None,
    },
    "Meta Lead Form": {
        "platform": "Meta Ads",
        "bid_strategy": "Highest volume (Advantage+ audience)",
        "daily_budget": 3000,
        "param_name": None,
        "current_param": None,
    },
}


def _resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


@dataclass(frozen=True)
class Settings:
    primary_provider: str
    fallback_provider: str
    ollama_base_url: str
    ollama_model: str
    ollama_timeout_seconds: int
    groq_api_key: str
    groq_model: str
    groq_timeout_seconds: int
    ai_max_retries: int
    ai_retry_base_seconds: float
    ai_temperature: float
    google_auth_mode: str
    google_service_account_file: Path
    google_oauth_client_file: Path
    google_oauth_token_file: Path
    google_spreadsheet_id: str
    google_spreadsheet_title: str
    input_excel_path: Path
    output_excel_path: Path
    log_level: str

    def safe_summary(self) -> dict[str, str | int | float | bool]:
        """Return configuration metadata without exposing any API secrets."""
        return {
            "primary_provider": self.primary_provider,
            "fallback_provider": self.fallback_provider,
            "ollama_base_url": self.ollama_base_url,
            "ollama_model": self.ollama_model,
            "groq_model": self.groq_model,
            "groq_configured": bool(
                self.groq_api_key and self.groq_api_key != "your_groq_api_key_here"
            ),
            "google_auth_mode": self.google_auth_mode,
            "google_spreadsheet_id_set": bool(self.google_spreadsheet_id),
            "input_excel_path": str(self.input_excel_path),
            "output_excel_path": str(self.output_excel_path),
        }


def get_settings(env_path: Path | None = None) -> Settings:
    """Load settings from .env and environment variables."""
    load_dotenv(dotenv_path=env_path or (PROJECT_ROOT / ".env"), override=False)

    primary = os.getenv("PRIMARY_PROVIDER") or os.getenv("LLM_PROVIDER") or "ollama"
    return Settings(
        primary_provider=primary.strip().lower(),
        fallback_provider=os.getenv("FALLBACK_PROVIDER", "groq").strip().lower(),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/"),
        ollama_model=os.getenv("OLLAMA_MODEL", "gpt-oss:20b").strip(),
        ollama_timeout_seconds=int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "120")),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip(),
        groq_timeout_seconds=int(os.getenv("GROQ_TIMEOUT_SECONDS", "45")),
        ai_max_retries=int(os.getenv("AI_MAX_RETRIES", "2")),
        ai_retry_base_seconds=float(os.getenv("AI_RETRY_BASE_SECONDS", "1.5")),
        ai_temperature=float(os.getenv("AI_TEMPERATURE", "0.1")),
        google_auth_mode=os.getenv("GOOGLE_AUTH_MODE", "service_account").strip().lower(),
        google_service_account_file=_resolve_path(
            os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "credentials/service_account.json")
        ),
        google_oauth_client_file=_resolve_path(
            os.getenv("GOOGLE_OAUTH_CLIENT_FILE", "credentials/oauth_client.json")
        ),
        google_oauth_token_file=_resolve_path(
            os.getenv("GOOGLE_OAUTH_TOKEN_FILE", "credentials/token.json")
        ),
        google_spreadsheet_id=os.getenv("GOOGLE_SPREADSHEET_ID", "").strip(),
        google_spreadsheet_title=os.getenv(
            "GOOGLE_SPREADSHEET_TITLE",
            "Nova Institute Campaign Analytics & AI Agent Report",
        ).strip(),
        input_excel_path=_resolve_path(
            os.getenv("INPUT_EXCEL_PATH", "data/Nova Institute Campaign Data.xlsx")
        ),
        output_excel_path=_resolve_path(
            os.getenv("OUTPUT_EXCEL_PATH", "reports/Nova_Institute_AI_Report.xlsx")
        ),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
    )
