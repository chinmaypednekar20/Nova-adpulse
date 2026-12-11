"""Tests for agency approval rules, budget rules, zero denominators, and metric reconciliation."""
import pandas as pd
import pytest

from agent.campaign_analyser import CampaignAnalyser
from agent.data_loader import load_from_excel
from agent.lead_classifier import LeadClassifier
from config.settings import PROJECT_ROOT
from evaluation.validation import validate_recommendation_against_agency_rules


@pytest.mark.parametrize(
    "pct,expected_human,expected_status",
    [
        (5.0, False, "Eligible for auto-approval"),
        (-5.0, False, "Eligible for auto-approval"),
        (0.0, False, "Eligible for auto-approval"),
        (5.01, True, "Awaiting human approval"),
        (-5.01, True, "Awaiting human approval"),
        (50.0, True, "Awaiting human approval"),
    ],
)
def test_five_percent_bid_approval_boundary(pct, expected_human, expected_status):
    req_human, _, status = validate_recommendation_against_agency_rules(
        change_type="bid_or_target_change",
        change_pct=pct,
    )
    assert req_human is expected_human
    assert status == expected_status


@pytest.mark.parametrize("pct", [1.0, -2.5, 33.3, -50.0])
def test_budget_change_always_requires_human_approval(pct):
    req_human, _, status = validate_recommendation_against_agency_rules(
        change_type="budget_change",
        change_pct=pct,
    )
    assert req_human is True
    assert status == "Awaiting human approval"


def test_campaign_pause_always_requires_human_approval():
    req_human, _, status = validate_recommendation_against_agency_rules(
        change_type="pause",
        change_pct=None,
    )
    assert req_human is True
    assert status == "Awaiting human approval"


def test_ad_copy_edit_is_forbidden():
    with pytest.raises(ValueError):
        validate_recommendation_against_agency_rules(
            change_type="ad_copy_edit",
            change_pct=0.0,
            touches_ad_copy=True,
        )


def test_zero_click_and_zero_lead_denominators_handled_safely():
    camp_df = pd.DataFrame(
        [
            {
                "Date": "2026-11-16",
                "Platform": "Google Ads",
                "Campaign": "Google Search – Brand",
                "Bid Strategy": "Manual CPC",
                "Target CPA (₹)": None,
                "Max CPC (₹)": 25.0,
                "Daily Budget (₹)": 1500,
                "Impressions": 0,
                "Clicks": 0,
                "Cost (₹)": 0,
                "Leads (platform)": 0,
                "Search Impr. Share (%)": None,
                "Impr. Share Lost – Budget (%)": None,
                "Impr. Share Lost – Rank (%)": None,
                "Frequency": None,
            }
        ]
    )
    crm_df = pd.DataFrame(
        columns=[
            "Lead ID", "Date", "Time", "Source", "Name", "Phone",
            "Email", "City", "Course Interested", "Message",
            "Cleaned Phone", "Label", "Interest", "Classification Reason",
            "Classification Method", "Confidence", "Manual Review Required",
        ]
    )
    summary = CampaignAnalyser(model_router=None).analyse(camp_df, crm_df)
    row = summary.campaign_rows[0]
    assert row["CTR (%)"] == 0.0
    assert row["Average CPC (₹)"] is None
    assert row["Cost per Platform Lead (₹)"] is None
    assert row["Cost per Valid Lead (₹)"] is None


def test_summary_metrics_reconcile_with_source_data():
    excel_path = PROJECT_ROOT / "data" / "Nova Institute Campaign Data.xlsx"
    if not excel_path.exists():
        pytest.skip("Local dataset not present")
    loaded = load_from_excel(excel_path)
    classified = LeadClassifier(model_router=None).classify(loaded.crm_df)
    summary = CampaignAnalyser(model_router=None).analyse(loaded.campaign_df, classified)

    assert len(summary.campaign_rows) == 4
    ov = summary.overall
    assert ov["total_spend"] == 164922
    assert ov["total_allocated_budget"] == 189000
    assert ov["platform_leads"] == 585
    assert ov["crm_enquiries"] == 436
    assert ov["valid_leads"] == 304
    assert ov["cost_per_valid_lead"] == 542.51
    assert ov["daily_valid_lead_avg"] == 21.71
    assert ov["meets_daily_lead_target"] is False
    assert ov["meets_cpl_target"] is True
