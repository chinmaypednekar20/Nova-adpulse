"""Tests for full CRM lead classification, interest assignment, and AI provider fallback."""
import pandas as pd
import pytest

from agent.data_loader import load_from_excel
from agent.lead_classifier import LeadClassifier
from config.settings import PROJECT_ROOT, VALID_INTEREST_LABELS, VALID_LEAD_LABELS, get_settings
from providers.base_provider import BaseProvider, ProviderError, ProviderResult
from providers.model_router import ModelRouter


class _FailingProvider(BaseProvider):
    name = "ollama"
    model = "mock-fail"

    def verify_model(self):
        return True, "ok"

    def generate_json(self, system_prompt, user_prompt, temperature=0.1):
        raise ProviderError("Simulated timeout")


class _MockSuccessProvider(BaseProvider):
    name = "groq"
    model = "mock-groq"

    def verify_model(self):
        return True, "ok"

    def generate_json(self, system_prompt, user_prompt, temperature=0.1):
        # Return valid JSON wrapped in markdown fences to also test controlled JSON repair
        return ProviderResult(
            provider="groq",
            model="mock-groq",
            raw_text="""```json
            {
              "classifications": [
                {
                  "message": "Admission process kya hai?",
                  "interest": "Warm",
                  "confidence": 0.91,
                  "reason": "Asks about MBA admission procedure in Hinglish.",
                  "manual_review_required": false
                },
                {
                  "message": "Is MAH-CET score required?",
                  "interest": "Warm",
                  "confidence": 0.94,
                  "reason": "Asks about entrance exam eligibility criteria.",
                  "manual_review_required": false
                }
              ]
            }
            ```""",
            latency_ms=42.0,
        )


def test_real_dataset_436_records_and_provider_fallback():
    excel_path = PROJECT_ROOT / "data" / "Nova Institute Campaign Data.xlsx"
    if not excel_path.exists():
        pytest.skip("Local dataset not present")

    from dataclasses import replace
    loaded = load_from_excel(excel_path)
    settings = replace(get_settings(), primary_provider="ollama", fallback_provider="groq")
    router = ModelRouter(
        settings,
        providers={"ollama": _FailingProvider(), "groq": _MockSuccessProvider()},
    )
    classifier = LeadClassifier(model_router=router)
    out = classifier.classify(loaded.crm_df)

    # 1. All 436 records processed
    assert len(out) == 436
    # 2. Every record receives exactly one permitted label
    assert out["Label"].isin(VALID_LEAD_LABELS).all()
    # 3. Only Valid leads receive an interest level
    assert (out[out["Label"] != "Valid"]["Interest"] == "").all()
    valid = out[out["Label"] == "Valid"]
    assert valid["Interest"].isin(VALID_INTEREST_LABELS).all()
    # 4. Missing messages -> Cold
    blank_valid = valid[valid["Message"].isna() | (valid["Message"].astype(str).str.strip() == "")]
    assert (blank_valid["Interest"] == "Cold").all()
    # 5. Exact deterministic counts
    assert len(valid) == 304
    assert int((out["Label"] == "Junk").sum()) == 99
    assert int((out["Label"] == "Duplicate").sum()) == 33
    # 6. Fallback provider succeeded after primary failed
    assert any(l.status == "fallback_success" for l in router.call_logs)
    assert any(l.status == "failed" for l in router.call_logs)
