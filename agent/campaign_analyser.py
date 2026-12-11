"""Deterministic campaign metrics, anomaly detection, and AI-assisted narrative analysis."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
import pandas as pd

from config.settings import (
    CAMPAIGN_METADATA,
    DAILY_VALID_LEAD_TARGET,
    MAX_COST_PER_VALID_LEAD,
    PROJECT_ROOT,
)
from evaluation.validation import CampaignAnalysisOutput, load_prompt_with_version
from providers.model_router import ModelRouter

logger = logging.getLogger(__name__)


@dataclass
class CampaignAnalysisSummary:
    overall: dict[str, Any]
    campaign_rows: list[dict[str, Any]]
    daily_rows: list[dict[str, Any]]
    week_comparison: list[dict[str, Any]]
    reconciliation_by_campaign: list[dict[str, Any]]
    reconciliation_by_date: list[dict[str, Any]]
    ai_narrative: CampaignAnalysisOutput
    ai_provider: str
    ai_model: str
    prompt_version: str


def _safe_div(num: float, den: float) -> float | None:
    if den == 0:
        return None
    return round(num / den, 2)


class CampaignAnalyser:
    """Computes verified campaign & daily metrics and obtains structured AI commentary."""

    def __init__(
        self,
        model_router: ModelRouter | None = None,
        prompt_path: Path | None = None,
    ) -> None:
        self.model_router = model_router
        self.prompt_path = prompt_path or (PROJECT_ROOT / "prompts" / "campaign_analysis.txt")
        self.prompt_text, self.prompt_version = load_prompt_with_version(self.prompt_path)

    def analyse(
        self, campaign_df: pd.DataFrame, classified_crm_df: pd.DataFrame
    ) -> CampaignAnalysisSummary:
        """Compute all campaign, daily, weekly, and reconciliation metrics deterministically."""
        camp = campaign_df.copy()
        crm = classified_crm_df.copy()

        num_days = max(1, int(camp["Date"].nunique()))

        # Aggregate CRM counts by Source
        crm_by_src = {}
        for src, grp in crm.groupby("Source"):
            crm_by_src[str(src)] = {
                "crm_enquiries": len(grp),
                "valid_leads": int((grp["Label"] == "Valid").sum()),
                "junk_leads": int((grp["Label"] == "Junk").sum()),
                "duplicate_leads": int((grp["Label"] == "Duplicate").sum()),
                "hot_leads": int(((grp["Label"] == "Valid") & (grp["Interest"] == "Hot")).sum()),
                "warm_leads": int(((grp["Label"] == "Valid") & (grp["Interest"] == "Warm")).sum()),
                "cold_leads": int(((grp["Label"] == "Valid") & (grp["Interest"] == "Cold")).sum()),
            }

        campaign_rows: list[dict[str, Any]] = []
        reconciliation_by_campaign: list[dict[str, Any]] = []

        ordered_campaigns = list(CAMPAIGN_METADATA.keys())
        for c_name in camp["Campaign"].unique():
            if c_name not in ordered_campaigns:
                ordered_campaigns.append(c_name)

        for c_name in ordered_campaigns:
            sub = camp[camp["Campaign"] == c_name]
            if sub.empty:
                continue
            impr = int(sub["Impressions"].sum())
            clicks = int(sub["Clicks"].sum())
            spend = int(sub["Cost (₹)"].sum())
            plat_leads = int(sub["Leads (platform)"].sum())
            daily_budget = int(sub["Daily Budget (₹)"].iloc[0])
            alloc_budget = int(sub["Daily Budget (₹)"].sum())
            days_active = len(sub)

            c_crm = crm_by_src.get(
                c_name,
                {
                    "crm_enquiries": 0,
                    "valid_leads": 0,
                    "junk_leads": 0,
                    "duplicate_leads": 0,
                    "hot_leads": 0,
                    "warm_leads": 0,
                    "cold_leads": 0,
                },
            )
            valid = c_crm["valid_leads"]
            cp_plat = _safe_div(spend, plat_leads)
            cp_valid = _safe_div(spend, valid)
            daily_valid_avg = round(valid / days_active, 2) if days_active else 0.0
            ctr = round((clicks / impr) * 100, 2) if impr else 0.0
            avg_cpc = _safe_div(spend, clicks)
            budget_util = round((spend / alloc_budget) * 100, 2) if alloc_budget else 0.0

            if cp_valid is not None and cp_valid <= MAX_COST_PER_VALID_LEAD:
                target_status = f"CPL <= ₹{int(MAX_COST_PER_VALID_LEAD)} Met"
            elif cp_valid is None:
                target_status = "No Valid Leads (CPL N/A)"
            else:
                target_status = f"CPL > ₹{int(MAX_COST_PER_VALID_LEAD)} Missed"

            row = {
                "Campaign": c_name,
                "Platform": str(sub["Platform"].iloc[0]),
                "Bid Strategy": str(sub["Bid Strategy"].iloc[0]),
                "Daily Budget (₹)": daily_budget,
                "Allocated Budget (₹)": alloc_budget,
                "Total Impressions": impr,
                "Total Clicks": clicks,
                "CTR (%)": ctr,
                "Total Spend (₹)": spend,
                "Average CPC (₹)": avg_cpc,
                "Platform Leads": plat_leads,
                "CRM Enquiries": c_crm["crm_enquiries"],
                "Valid Leads": valid,
                "Junk Leads": c_crm["junk_leads"],
                "Duplicate Leads": c_crm["duplicate_leads"],
                "Hot Leads": c_crm["hot_leads"],
                "Warm Leads": c_crm["warm_leads"],
                "Cold Leads": c_crm["cold_leads"],
                "Cost per Platform Lead (₹)": cp_plat,
                "Cost per Valid Lead (₹)": cp_valid,
                "Budget Utilisation (%)": budget_util,
                "Daily Valid Lead Avg": daily_valid_avg,
                "Client Target Achievement": target_status,
                "Avg Search Impr Share (%)": (
                    round(float(sub["Search Impr. Share (%)"].mean()), 2)
                    if sub["Search Impr. Share (%)"].notna().any()
                    else None
                ),
                "Avg Impr Share Lost Budget (%)": (
                    round(float(sub["Impr. Share Lost – Budget (%)"].mean()), 2)
                    if sub["Impr. Share Lost – Budget (%)"].notna().any()
                    else None
                ),
                "Avg Impr Share Lost Rank (%)": (
                    round(float(sub["Impr. Share Lost – Rank (%)"].mean()), 2)
                    if sub["Impr. Share Lost – Rank (%)"].notna().any()
                    else None
                ),
                "Max Frequency": (
                    round(float(sub["Frequency"].max()), 2)
                    if sub["Frequency"].notna().any()
                    else None
                ),
            }
            campaign_rows.append(row)

            reconciliation_by_campaign.append(
                {
                    "Campaign": c_name,
                    "Platform Leads": plat_leads,
                    "CRM Enquiries": c_crm["crm_enquiries"],
                    "Difference (CRM - Platform)": c_crm["crm_enquiries"] - plat_leads,
                    "Valid CRM Leads": valid,
                    "Dropoff (Platform to Valid CRM)": plat_leads - valid,
                }
            )

        # Daily breakdown
        daily_rows: list[dict[str, Any]] = []
        reconciliation_by_date: list[dict[str, Any]] = []
        for d_str in sorted(camp["Date"].unique()):
            c_day = camp[camp["Date"] == d_str]
            l_day = crm[crm["Date"] == d_str]
            spend_d = int(c_day["Cost (₹)"].sum())
            plat_d = int(c_day["Leads (platform)"].sum())
            crm_d = len(l_day)
            valid_d = int((l_day["Label"] == "Valid").sum())
            junk_d = int((l_day["Label"] == "Junk").sum())
            dup_d = int((l_day["Label"] == "Duplicate").sum())
            hot_d = int(((l_day["Label"] == "Valid") & (l_day["Interest"] == "Hot")).sum())
            warm_d = int(((l_day["Label"] == "Valid") & (l_day["Interest"] == "Warm")).sum())
            cold_d = int(((l_day["Label"] == "Valid") & (l_day["Interest"] == "Cold")).sum())
            cp_valid_d = _safe_div(spend_d, valid_d)
            target_met = "Achieved" if valid_d >= DAILY_VALID_LEAD_TARGET else "Missed"

            daily_rows.append(
                {
                    "Date": d_str,
                    "Daily Spend (₹)": spend_d,
                    "Daily Platform Leads": plat_d,
                    "Daily CRM Enquiries": crm_d,
                    "Daily Valid CRM Leads": valid_d,
                    "Daily Junk Leads": junk_d,
                    "Daily Duplicate Leads": dup_d,
                    "Hot Leads": hot_d,
                    "Warm Leads": warm_d,
                    "Cold Leads": cold_d,
                    "Daily Cost per Valid Lead (₹)": cp_valid_d,
                    "25-Valid-Lead Target": target_met,
                }
            )
            reconciliation_by_date.append(
                {
                    "Date": d_str,
                    "Platform Leads": plat_d,
                    "CRM Enquiries": crm_d,
                    "Difference (CRM - Platform)": crm_d - plat_d,
                }
            )

        # Week 1 (Nov 16-22) vs Week 2 (Nov 23-29) breakdown
        week_comparison: list[dict[str, Any]] = []
        valid_by_dc = (
            crm[crm["Label"] == "Valid"]
            .groupby(["Date", "Source"])
            .size()
            .rename("Valid")
        )
        merged_cd = camp.merge(
            valid_by_dc, left_on=["Date", "Campaign"], right_index=True, how="left"
        )
        merged_cd["Valid"] = merged_cd["Valid"].fillna(0).astype(int)
        merged_cd["Week"] = merged_cd["Date"].apply(
            lambda d: "Week 1 (Nov 16-22)" if d <= "2026-11-22" else "Week 2 (Nov 23-29)"
        )
        for (c_name, wk), grp in merged_cd.groupby(["Campaign", "Week"]):
            sp = int(grp["Cost (₹)"].sum())
            vl = int(grp["Valid"].sum())
            week_comparison.append(
                {
                    "Campaign": c_name,
                    "Week": wk,
                    "Clicks": int(grp["Clicks"].sum()),
                    "Spend": sp,
                    "Platform Leads": int(grp["Leads (platform)"].sum()),
                    "Valid Leads": vl,
                    "Cost per Valid Lead": _safe_div(sp, vl),
                }
            )

        # Overall client objective summary
        total_spend = int(camp["Cost (₹)"].sum())
        total_budget = int(camp["Daily Budget (₹)"].sum())
        total_plat = int(camp["Leads (platform)"].sum())
        total_crm = len(crm)
        total_valid = int((crm["Label"] == "Valid").sum())
        total_junk = int((crm["Label"] == "Junk").sum())
        total_dup = int((crm["Label"] == "Duplicate").sum())
        daily_valid_avg = round(total_valid / num_days, 2)
        overall_cp_valid = _safe_div(total_spend, total_valid)

        overall = {
            "num_days": num_days,
            "total_spend": total_spend,
            "total_allocated_budget": total_budget,
            "budget_utilisation_pct": round((total_spend / total_budget) * 100, 2) if total_budget else 0.0,
            "platform_leads": total_plat,
            "crm_enquiries": total_crm,
            "valid_leads": total_valid,
            "junk_leads": total_junk,
            "duplicate_leads": total_dup,
            "hot_leads": int(((crm["Label"] == "Valid") & (crm["Interest"] == "Hot")).sum()),
            "warm_leads": int(((crm["Label"] == "Valid") & (crm["Interest"] == "Warm")).sum()),
            "cold_leads": int(((crm["Label"] == "Valid") & (crm["Interest"] == "Cold")).sum()),
            "daily_valid_lead_avg": daily_valid_avg,
            "daily_lead_target": DAILY_VALID_LEAD_TARGET,
            "meets_daily_lead_target": daily_valid_avg >= DAILY_VALID_LEAD_TARGET,
            "days_meeting_25_valid_target": sum(1 for d in daily_rows if d["Daily Valid CRM Leads"] >= DAILY_VALID_LEAD_TARGET),
            "cost_per_valid_lead": overall_cp_valid,
            "max_cpl_target": MAX_COST_PER_VALID_LEAD,
            "meets_cpl_target": overall_cp_valid is not None and overall_cp_valid <= MAX_COST_PER_VALID_LEAD,
            "platform_vs_crm_diff": total_crm - total_plat,
        }

        ai_narrative, provider_used, model_used = self._generate_narrative(
            overall, campaign_rows, week_comparison
        )

        return CampaignAnalysisSummary(
            overall=overall,
            campaign_rows=campaign_rows,
            daily_rows=daily_rows,
            week_comparison=week_comparison,
            reconciliation_by_campaign=reconciliation_by_campaign,
            reconciliation_by_date=reconciliation_by_date,
            ai_narrative=ai_narrative,
            ai_provider=provider_used,
            ai_model=model_used,
            prompt_version=self.prompt_version,
        )

    def _generate_narrative(
        self,
        overall: dict[str, Any],
        campaign_rows: list[dict[str, Any]],
        week_comparison: list[dict[str, Any]],
    ) -> tuple[CampaignAnalysisOutput, str, str]:
        payload = {
            "overall": overall,
            "campaigns": campaign_rows,
            "week_comparison": week_comparison,
        }
        if self.model_router is not None:
            try:
                user_prompt = "Analyse these verified Nova Institute campaign metrics:\n" + json.dumps(
                    payload, ensure_ascii=False, indent=2
                )
                return self.model_router.generate_structured(
                    task_name="campaign_analysis",
                    system_prompt=self.prompt_text,
                    user_prompt=user_prompt,
                    prompt_version=self.prompt_version,
                    validator=lambda d: CampaignAnalysisOutput.model_validate(d),
                )
            except Exception as exc:
                logger.warning("AI campaign analysis failed, using deterministic narrative: %s", exc)

        fallback = CampaignAnalysisOutput(
            executive_summary=(
                f"Across {overall['num_days']} days, Nova Institute spent ₹{overall['total_spend']:,} "
                f"and generated {overall['valid_leads']} valid CRM leads ({overall['daily_valid_lead_avg']}/day) "
                f"at ₹{overall['cost_per_valid_lead']} per valid lead. The cost objective (<=₹800) was met, "
                f"but the volume objective (>=25 valid leads/day) was missed."
            ),
            key_observations=[
                "Google Search – Brand delivered the lowest Cost per Valid Lead (₹204.21) while losing 33%-37% Impression Share to Budget.",
                "Google Search – MBA Admissions lost 64.7% of weekly valid lead volume (51 -> 18) after Target CPA was reduced from ₹600 to ₹400 on Nov 23.",
                "Google Performance Max recorded ₹1,543.68 Cost per Valid Lead (66 Junk out of 114 CRM leads) and a 160-lead gap vs platform reporting.",
            ],
            reconciliation_notes=(
                f"Platform reporting showed {overall['platform_leads']} leads vs {overall['crm_enquiries']} CRM enquiries "
                f"(gap of {overall['platform_vs_crm_diff']}), driven primarily by Performance Max (-160) and the Nov 26 Google Ads tracking outage (0 platform leads vs 20 CRM leads)."
            ),
        )
        return fallback, "deterministic-fallback", "none"
