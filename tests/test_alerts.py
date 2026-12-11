"""Tests for all 3 daily alert rules and idempotent deduplication."""
import pandas as pd
import pytest

from agent.alert_manager import AlertManager
from agent.data_loader import load_from_excel
from agent.lead_classifier import LeadClassifier
from config.settings import PROJECT_ROOT


def test_all_three_alert_conditions_and_deduplication():
    camp_df = pd.DataFrame(
        [
            # Triggers ZERO_PLATFORM_LEADS_WITH_CLICKS + HIGH_COST_PER_VALID_LEAD (0 valid leads)
            {"Date": "2026-11-26", "Campaign": "Google Search – Brand", "Clicks": 50, "Cost (₹)": 1400, "Daily Budget (₹)": 1500, "Leads (platform)": 0},
            # Triggers BUDGET_OVERSPEND_120PCT + HIGH_COST_PER_VALID_LEAD (5000 / 1 > 1200)
            {"Date": "2026-11-20", "Campaign": "Google Performance Max", "Clicks": 200, "Cost (₹)": 5000, "Daily Budget (₹)": 4000, "Leads (platform)": 10},
        ]
    )
    crm_df = pd.DataFrame(
        [
            {"Date": "2026-11-20", "Source": "Google Performance Max", "Label": "Valid"},
        ]
    )

    mgr = AlertManager()
    first = mgr.evaluate_daily_alerts(camp_df, crm_df)
    types = set(first["Alert Type"])
    assert types == {
        "ZERO_PLATFORM_LEADS_WITH_CLICKS",
        "HIGH_COST_PER_VALID_LEAD",
        "BUDGET_OVERSPEND_120PCT",
    }
    assert len(first) == 4

    # Simulate human updating status on an alert, then rerun -> no duplicates & status preserved
    first.loc[0, "Alert Status"] = "Acknowledged"
    second = mgr.evaluate_daily_alerts(camp_df, crm_df, existing_alerts_df=first)
    assert len(second) == 4
    assert "Acknowledged" in set(second["Alert Status"])


def test_real_dataset_alert_count_and_idempotency():
    excel_path = PROJECT_ROOT / "data" / "Nova Institute Campaign Data.xlsx"
    if not excel_path.exists():
        pytest.skip("Local dataset not present")
    loaded = load_from_excel(excel_path)
    classified = LeadClassifier(model_router=None).classify(loaded.crm_df)

    mgr = AlertManager()
    alerts_1 = mgr.evaluate_daily_alerts(loaded.campaign_df, classified)
    assert len(alerts_1) == 13
    counts = alerts_1["Alert Type"].value_counts().to_dict()
    assert counts["ZERO_PLATFORM_LEADS_WITH_CLICKS"] == 3
    assert counts["HIGH_COST_PER_VALID_LEAD"] == 9
    assert counts["BUDGET_OVERSPEND_120PCT"] == 1

    alerts_2 = mgr.evaluate_daily_alerts(loaded.campaign_df, classified, existing_alerts_df=alerts_1)
    assert len(alerts_2) == 13
    assert alerts_1["Alert Key"].tolist() == alerts_2["Alert Key"].tolist()
