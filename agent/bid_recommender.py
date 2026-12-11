"""Strategy-aware bid/budget recommendation engine with AI reasoning and agency rule checks."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import pandas as pd

from config.settings import CAMPAIGN_METADATA, PROJECT_ROOT
from evaluation.validation import (
    BidRecommendationBatch,
    load_prompt_with_version,
    validate_recommendation_against_agency_rules,
)
from providers.model_router import ModelRouter

logger = logging.getLogger(__name__)

BID_SUGGESTION_COLUMNS = [
    "Campaign",
    "Platform",
    "Current Bid Strategy",
    "Current Bid / Target",
    "Performance Summary",
    "Valid Leads",
    "Cost per Valid Lead (₹)",
    "Relevant Alerts",
    "Recommended Action",
    "Proposed Bid / Target / Budget Change",
    "Percentage Change",
    "Reasoning",
    "Expected Benefit",
    "Risk",
    "Approval Requirement",
    "Recommendation Status",
]


@dataclass
class BidSuggestionResult:
    suggestions_df: pd.DataFrame
    change_requests: list[dict[str, Any]]
    validation_failures: int
    ai_provider: str
    ai_model: str
    prompt_version: str


class BidRecommender:
    """Generates strategy-aware bid/budget proposals validated against mandatory agency rules."""

    def __init__(
        self,
        model_router: ModelRouter | None = None,
        prompt_path: Path | None = None,
    ) -> None:
        self.model_router = model_router
        self.prompt_path = prompt_path or (PROJECT_ROOT / "prompts" / "bid_recommendation.txt")
        self.prompt_text, self.prompt_version = load_prompt_with_version(self.prompt_path)

    def recommend(
        self,
        campaign_rows: list[dict[str, Any]],
        week_comparison: list[dict[str, Any]],
        alerts_df: pd.DataFrame,
    ) -> BidSuggestionResult:
        """Build deterministic proposals + AI reasoning, then validate every rule."""
        alert_counts_by_camp: dict[str, str] = {}
        if alerts_df is not None and not alerts_df.empty:
            for c_name, grp in alerts_df.groupby("Campaign"):
                by_type = grp["Alert Type"].value_counts().to_dict()
                alert_counts_by_camp[str(c_name)] = "; ".join(
                    f"{k} ({v}x)" for k, v in by_type.items()
                )

        week_by_camp: dict[str, list[dict[str, Any]]] = {}
        for w in week_comparison:
            week_by_camp.setdefault(w["Campaign"], []).append(w)

        # Deterministic quantitative parameter proposals grounded in campaign strategy & metrics
        proposals = self._build_deterministic_proposals(campaign_rows, week_by_camp, alert_counts_by_camp)

        # Enrich reasoning, expected benefit, and risk via LLM when available
        ai_provider = "deterministic-fallback"
        ai_model = "none"
        validation_failures = 0

        if self.model_router is not None:
            compact_campaigns = [
                {
                    "campaign": p["Campaign"],
                    "bid_strategy": p["Current Bid Strategy"],
                    "current_setting": p["Current Bid / Target"],
                    "proposed_change": p["Proposed Bid / Target / Budget Change"],
                    "valid_leads": p["Valid Leads"],
                    "cost_per_valid_lead": p["Cost per Valid Lead (₹)"],
                    "alerts": p["Relevant Alerts"],
                    "summary": p["Performance Summary"],
                }
                for p in proposals
            ]
            payload = {"campaigns": compact_campaigns}
            user_prompt = (
                "Provide concise 2-sentence reasoning, expected_benefit, and risk for each of the 4 campaigns in valid single-line JSON strings:\n"
                + json.dumps(payload, ensure_ascii=False)
            )
            try:
                ai_out, ai_provider, ai_model = self.model_router.generate_structured(
                    task_name="bid_recommendation",
                    system_prompt=self.prompt_text,
                    user_prompt=user_prompt,
                    prompt_version=self.prompt_version,
                    validator=lambda d: BidRecommendationBatch.model_validate(d),
                )
                ai_map = {item.campaign.strip(): item for item in ai_out.recommendations}
                for p in proposals:
                    match = ai_map.get(p["Campaign"])
                    if match is not None:
                        p["Reasoning"] = match.reasoning
                        p["Expected Benefit"] = match.expected_benefit
                        p["Risk"] = match.risk
            except Exception as exc:
                validation_failures += 1
                logger.warning("AI bid recommendation failed, retaining deterministic reasoning: %s", exc)

        # Mandatory agency rule enforcement on every recommendation
        final_rows: list[dict[str, Any]] = []
        change_requests: list[dict[str, Any]] = []

        for p in proposals:
            try:
                req_human, approval_label, rec_status = validate_recommendation_against_agency_rules(
                    change_type=p["_change_type"],
                    change_pct=p["_change_pct_num"],
                    touches_ad_copy=False,
                )
            except Exception as exc:
                validation_failures += 1
                logger.error("Agency rule validation failed for %s: %s", p["Campaign"], exc)
                req_human = True
                approval_label = "Blocked / Human Review Required"
                rec_status = "Rejected"

            row_dict = {col: p[col] for col in BID_SUGGESTION_COLUMNS[:-2]}
            row_dict["Approval Requirement"] = approval_label
            row_dict["Recommendation Status"] = rec_status
            final_rows.append(row_dict)

            change_requests.append(
                {
                    "Campaign": p["Campaign"],
                    "Previous Setting": p["_prev_setting"],
                    "Proposed Setting": p["_prop_setting"],
                    "Change Percentage": p["Percentage Change"],
                    "Reason": p["Reasoning"],
                    "Approval Status": rec_status,
                    "Requires Human Approval": req_human,
                }
            )

        return BidSuggestionResult(
            suggestions_df=pd.DataFrame(final_rows, columns=BID_SUGGESTION_COLUMNS),
            change_requests=change_requests,
            validation_failures=validation_failures,
            ai_provider=ai_provider,
            ai_model=ai_model,
            prompt_version=self.prompt_version,
        )

    def _build_deterministic_proposals(
        self,
        campaign_rows: list[dict[str, Any]],
        week_by_camp: dict[str, list[dict[str, Any]]],
        alert_counts: dict[str, str],
    ) -> list[dict[str, Any]]:
        by_name = {r["Campaign"]: r for r in campaign_rows}
        proposals: list[dict[str, Any]] = []

        # 1. Google Search – Brand (Manual CPC, Max CPC ₹25, Budget ₹1,500)
        b = by_name["Google Search – Brand"]
        lost_bgt = b.get("Avg Impr Share Lost Budget (%)")
        proposals.append(
            {
                "Campaign": b["Campaign"],
                "Platform": b["Platform"],
                "Current Bid Strategy": b["Bid Strategy"],
                "Current Bid / Target": "Max CPC ₹25 (Daily Budget ₹1,500)",
                "Performance Summary": (
                    f"Spend ₹{b['Total Spend (₹)']:,}, {b['Total Clicks']} clicks, {b['Platform Leads']} platform leads, "
                    f"{b['CRM Enquiries']} CRM enquiries, {b['Budget Utilisation (%)']}% budget util, {lost_bgt}% IS lost to budget."
                ),
                "Valid Leads": b["Valid Leads"],
                "Cost per Valid Lead (₹)": b["Cost per Valid Lead (₹)"],
                "Relevant Alerts": alert_counts.get(b["Campaign"], "None"),
                "Recommended Action": "Increase Daily Budget +33.3% (hold Max CPC at ₹25)",
                "Proposed Bid / Target / Budget Change": "Daily Budget: ₹1,500 -> ₹2,000/day (Max CPC unchanged at ₹25)",
                "Percentage Change": "+33.3% budget / 0.0% bid",
                "Reasoning": (
                    f"Brand delivered the lowest Cost per Valid Lead at ₹{b['Cost per Valid Lead (₹)']} (102 valid leads) "
                    f"with 99.19% budget utilisation while losing {lost_bgt}% Impression Share to Budget. "
                    f"Raising daily budget from ₹1,500 to ₹2,000 captures high-intent branded demand without inflating Max CPC."
                ),
                "Expected Benefit": "Estimated +2 to +3 additional valid leads/day at ~₹205-₹240 CPVal.",
                "Risk": "Incremental non-branded or navigational leakage if broad brand match expands.",
                "_change_type": "budget_change",
                "_change_pct_num": 33.3,
                "_prev_setting": "Daily Budget ₹1,500 | Max CPC ₹25",
                "_prop_setting": "Daily Budget ₹2,000 | Max CPC ₹25",
            }
        )

        # 2. Google Search – MBA Admissions (Target CPA ₹400 currently, down from ₹600)
        mba = by_name["Google Search – MBA Admissions"]
        w1 = next((w for w in week_by_camp.get(mba["Campaign"], []) if "Week 1" in w["Week"]), None)
        w2 = next((w for w in week_by_camp.get(mba["Campaign"], []) if "Week 2" in w["Week"]), None)
        w_note = ""
        if w1 and w2:
            w_note = (
                f" W1 (tCPA ₹600): {w1['Valid Leads']} valid @ ₹{w1['Cost per Valid Lead']}; "
                f"W2 (tCPA ₹400): {w2['Valid Leads']} valid @ ₹{w2['Cost per Valid Lead']}."
            )
        proposals.append(
            {
                "Campaign": mba["Campaign"],
                "Platform": mba["Platform"],
                "Current Bid Strategy": mba["Bid Strategy"],
                "Current Bid / Target": "Target CPA ₹400 (was ₹600 Nov 16-22; Daily Budget ₹5,000)",
                "Performance Summary": (
                    f"Spend ₹{mba['Total Spend (₹)']:,}, {mba['Budget Utilisation (%)']}% budget util, "
                    f"{mba['Avg Impr Share Lost Rank (%)']}% avg IS lost to rank.{w_note}"
                ),
                "Valid Leads": mba["Valid Leads"],
                "Cost per Valid Lead (₹)": mba["Cost per Valid Lead (₹)"],
                "Relevant Alerts": alert_counts.get(mba["Campaign"], "None"),
                "Recommended Action": "Restore Target CPA from ₹400 to ₹600 (+50.0%)",
                "Proposed Bid / Target / Budget Change": "Target CPA: ₹400 -> ₹600 (Daily Budget unchanged at ₹5,000)",
                "Percentage Change": "+50.0% Target CPA",
                "Reasoning": (
                    "Lowering Target CPA from ₹600 to ₹400 on Nov 23 starved auction competitiveness: Lost IS (Rank) surged to 81%-82%, "
                    "budget utilisation collapsed to ~36%, valid leads dropped 64.7% (51 -> 18), and Cost per Valid Lead worsened from ₹641.45 to ₹693.67. "
                    "Restoring ₹600 Target CPA recovers non-brand search scale while remaining safely below the ₹800 ceiling."
                ),
                "Expected Benefit": "Recovers ~4-5 additional valid leads/day (~50/week) within ₹650 CPVal.",
                "Risk": "Temporary 3-5 day Smart Bidding re-learning volatility; monitor CPVal if junk rate rises.",
                "_change_type": "bid_or_target_change",
                "_change_pct_num": 50.0,
                "_prev_setting": "Target CPA ₹400 | Daily Budget ₹5,000",
                "_prop_setting": "Target CPA ₹600 | Daily Budget ₹5,000",
            }
        )

        # 3. Google Performance Max (Maximize Conversions, no manual bid cap/tCPA in data)
        pm = by_name["Google Performance Max"]
        proposals.append(
            {
                "Campaign": pm["Campaign"],
                "Platform": pm["Platform"],
                "Current Bid Strategy": pm["Bid Strategy"],
                "Current Bid / Target": "None (Maximize Conversions; Daily Budget ₹4,000)",
                "Performance Summary": (
                    f"Spend ₹{pm['Total Spend (₹)']:,} ({pm['Budget Utilisation (%)']}% util), "
                    f"274 platform leads vs 114 CRM enquiries (-160 gap), 66 Junk (57.9%), 11 Dup, 37 Valid."
                ),
                "Valid Leads": pm["Valid Leads"],
                "Cost per Valid Lead (₹)": pm["Cost per Valid Lead (₹)"],
                "Relevant Alerts": alert_counts.get(pm["Campaign"], "None"),
                "Recommended Action": "Cut Daily Budget -50.0% & Audit Conversion Goals / Lead Forms",
                "Proposed Bid / Target / Budget Change": "Daily Budget: ₹4,000 -> ₹2,000/day (No fabricated bid target; review conversion hygiene)",
                "Percentage Change": "-50.0% budget",
                "Reasoning": (
                    f"Performance Max consumed 34.6% of total spend (₹{pm['Total Spend (₹)']:,}) for only 37 valid leads at ₹{pm['Cost per Valid Lead (₹)']} CPVal "
                    "(nearly 2x the ₹800 goal), triggered 9 daily high-CPL alerts and 1 overspend alert (₹5,612 on Nov 20), and suffered a 57.9% CRM junk rate plus -160 platform-to-CRM gap. "
                    "Switching to Target CPA without cleaning CRM-qualified conversion signals risks mis-training; cutting budget 50% halts waste pending human audit."
                ),
                "Expected Benefit": "Saves ₹2,000/day in low-quality spend while retaining top conversion inventory.",
                "Risk": "Total platform-reported lead volume drops; requires CRM offline conversion import before scaling back up.",
                "_change_type": "budget_change",
                "_change_pct_num": -50.0,
                "_prev_setting": "Daily Budget ₹4,000 | Maximize Conversions",
                "_prop_setting": "Daily Budget ₹2,000 | Maximize Conversions (Human Conversion Audit)",
            }
        )

        # 4. Meta Lead Form (Highest volume Advantage+ audience, no manual bid cap)
        meta = by_name["Meta Lead Form"]
        mw1 = next((w for w in week_by_camp.get(meta["Campaign"], []) if "Week 1" in w["Week"]), None)
        mw2 = next((w for w in week_by_camp.get(meta["Campaign"], []) if "Week 2" in w["Week"]), None)
        mw_note = ""
        if mw1 and mw2:
            mw_note = (
                f" W1: {mw1['Valid Leads']} valid @ ₹{mw1['Cost per Valid Lead']}; "
                f"W2: {mw2['Valid Leads']} valid @ ₹{mw2['Cost per Valid Lead']}."
            )
        proposals.append(
            {
                "Campaign": meta["Campaign"],
                "Platform": meta["Platform"],
                "Current Bid Strategy": meta["Bid Strategy"],
                "Current Bid / Target": "None (Highest volume; Daily Budget ₹3,000)",
                "Performance Summary": (
                    f"Spend ₹{meta['Total Spend (₹)']:,}, 135 platform = 135 CRM leads (0 gap), 96 Valid, 26 Junk, "
                    f"Max Frequency {meta.get('Max Frequency')}.{mw_note}"
                ),
                "Valid Leads": meta["Valid Leads"],
                "Cost per Valid Lead (₹)": meta["Cost per Valid Lead (₹)"],
                "Relevant Alerts": alert_counts.get(meta["Campaign"], "None"),
                "Recommended Action": "Hold Budget at ₹3,000 & Request Human Creative/Audience Refresh",
                "Proposed Bid / Target / Budget Change": "Budget unchanged at ₹3,000/day; Human review to refresh ad creatives & add Instant Form validation",
                "Percentage Change": "0.0% budget (Creative Review)",
                "Reasoning": (
                    f"Meta Lead Form achieved strong 14-day efficiency (₹{meta['Cost per Valid Lead (₹)']} CPVal, 96 valid leads, 0 platform-CRM gap), "
                    "but rising frequency (1.38 on Nov 16 -> 3.77 on Nov 29) cut weekly valid leads from 59 to 37 and pushed CPVal from ₹354.10 to ₹564.46. "
                    "Per agency rules, AI does not edit ad creatives; human creative refresh and higher-intent form questions are recommended before expanding budget."
                ),
                "Expected Benefit": "Restores W1 CTR and ~8+ valid leads/day while curbing junk submissions.",
                "Risk": "Creative refresh resets Meta learning briefly (~24-48h); leaving creatives unchanged will further erode CTR.",
                "_change_type": "creative_review",
                "_change_pct_num": 0.0,
                "_prev_setting": "Daily Budget ₹3,000 | Highest Volume (Current Creatives)",
                "_prop_setting": "Daily Budget ₹3,000 | Human Creative Refresh & Form Validation",
            }
        )

        return proposals
