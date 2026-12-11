"""Tests for recommendations, Change Log idempotency, WhatsApp <=6 lines, and repeated runs."""
import pandas as pd
import pytest

from agent.alert_manager import AlertManager
from agent.bid_recommender import BidRecommender
from agent.campaign_analyser import CampaignAnalyser
from agent.change_log import ChangeLogManager
from agent.client_report import ClientReportGenerator
from agent.data_loader import load_from_excel
from agent.lead_classifier import LeadClassifier
from agent.orchestrator import AgentOrchestrator
from config.settings import PROJECT_ROOT, get_settings
from providers.base_provider import BaseProvider, ProviderResult
from providers.model_router import ModelRouter


class _LongWhatsAppProvider(BaseProvider):
    name = "ollama"
    model = "mock-long"

    def verify_model(self):
        return True, "ok"

    def generate_json(self, system_prompt, user_prompt, temperature=0.1):
        # Deliberately violates 6-line limit (8 lines) to verify validation rejection & fallback
        return ProviderResult(
            provider="ollama",
            model="mock-long",
            raw_text='{"whatsapp_message": "1\\n2\\n3\\n4\\n5\\n6\\n7\\n8"}',
            latency_ms=10.0,
        )


def test_whatsapp_update_never_exceeds_six_lines():
    from dataclasses import replace
    settings = replace(get_settings(), primary_provider="ollama", fallback_provider="groq")
    router = ModelRouter(settings, providers={"ollama": _LongWhatsAppProvider()})
    gen = ClientReportGenerator(model_router=router)
    overall = {
        "total_spend": 164922,
        "valid_leads": 304,
        "daily_valid_lead_avg": 21.71,
        "cost_per_valid_lead": 542.51,
    }
    res = gen.generate_whatsapp_update(overall=overall, campaign_rows=[], alerts_count=13)
    assert res.line_count <= 6
    assert len([ln for ln in res.message.splitlines() if ln.strip()]) <= 6


def test_recommendations_and_changelog_idempotency():
    excel_path = PROJECT_ROOT / "data" / "Nova Institute Campaign Data.xlsx"
    if not excel_path.exists():
        pytest.skip("Local dataset not present")
    loaded = load_from_excel(excel_path)
    classified = LeadClassifier(model_router=None).classify(loaded.crm_df)
    summary = CampaignAnalyser(model_router=None).analyse(loaded.campaign_df, classified)
    alerts_df = AlertManager().evaluate_daily_alerts(loaded.campaign_df, classified)

    rec = BidRecommender(model_router=None).recommend(
        summary.campaign_rows, summary.week_comparison, alerts_df
    )
    assert len(rec.suggestions_df) == 4
    assert rec.validation_failures == 0
    # Never labeled as Applied before authorised human action
    assert not (rec.suggestions_df["Recommendation Status"] == "Applied").any()

    chg_mgr = ChangeLogManager()
    log1 = chg_mgr.update_change_log(rec.change_requests, run_timestamp="2026-12-12 00:00:00 UTC")
    assert len(log1) == 4
    assert (log1["Application Status"] == "Not Applied").all()

    # Simulate human approving row 0, then rerun -> preserved without duplication
    log1.loc[0, "Approval Status"] = "Approved"
    log1.loc[0, "Reviewer"] = "Senior Manager"
    log2 = chg_mgr.update_change_log(rec.change_requests, existing_log_df=log1)
    assert len(log2) == 4
    assert log2.loc[0, "Approval Status"] == "Approved"
    assert log2.loc[0, "Reviewer"] == "Senior Manager"


def test_orchestrator_repeated_runs_do_not_corrupt_outputs(tmp_path):
    excel_path = PROJECT_ROOT / "data" / "Nova Institute Campaign Data.xlsx"
    if not excel_path.exists():
        pytest.skip("Local dataset not present")
    settings = get_settings()
    # Redirect output excel path to temp for isolated test
    from dataclasses import replace
    test_settings = replace(settings, output_excel_path=tmp_path / "test_out.xlsx")

    orch = AgentOrchestrator(test_settings, use_ai=False, sync_google_sheets=False)
    r1 = orch.run()
    r2 = orch.run()

    assert len(r1.classified_crm_df) == len(r2.classified_crm_df) == 436
    assert len(r1.alerts_df) == len(r2.alerts_df) == 13
    assert len(r1.change_log_df) == len(r2.change_log_df) == 4
    assert r2.output_excel_path.exists()
