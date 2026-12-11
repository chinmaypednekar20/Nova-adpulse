"""Daily anomaly alerting with idempotent deduplication by (Date, Campaign, Alert Type)."""
from __future__ import annotations

import logging
from typing import Any
import pandas as pd

from config.settings import (
    ALERT_BUDGET_OVERSPEND_RATIO,
    ALERT_HIGH_CPVAL_THRESHOLD,
)

logger = logging.getLogger(__name__)

ALERT_COLUMNS = [
    "Alert Key",
    "Date",
    "Campaign",
    "Alert Type",
    "Severity",
    "Observed Value",
    "Threshold",
    "Explanation",
    "Recommended Response",
    "Alert Status",
]


class AlertManager:
    """Evaluates historical and daily data independently and deduplicates alerts across runs."""

    def evaluate_daily_alerts(
        self,
        campaign_df: pd.DataFrame,
        classified_crm_df: pd.DataFrame,
        existing_alerts_df: pd.DataFrame | None = None,
    ) -> pd.DataFrame:
        """
        Evaluate each (Date, Campaign) row independently for:
        1. Clicks > 0 and Platform Leads == 0
        2. Cost per Valid Lead > ₹1,200 (or ₹0 valid leads with >₹0 spend)
        3. Spend > 120% of Daily Budget

        Idempotent: preserves existing rows by unique Alert Key (Date|Campaign|Alert Type)
        so reruns never create duplicates.
        """
        valid_counts = (
            classified_crm_df[classified_crm_df["Label"] == "Valid"]
            .groupby(["Date", "Source"])
            .size()
            .to_dict()
        )
        crm_total_counts = (
            classified_crm_df.groupby(["Date", "Source"]).size().to_dict()
        )

        generated: dict[str, dict[str, Any]] = {}

        for _, row in campaign_df.sort_values(["Date", "Campaign"]).iterrows():
            date_str = str(row["Date"])
            campaign = str(row["Campaign"])
            clicks = int(row["Clicks"])
            spend = int(row["Cost (₹)"])
            budget = int(row["Daily Budget (₹)"])
            plat_leads = int(row["Leads (platform)"])
            valid_leads = int(valid_counts.get((date_str, campaign), 0))
            crm_leads = int(crm_total_counts.get((date_str, campaign), 0))

            # Rule 1: Clicks > 0 and zero platform-reported leads
            if clicks > 0 and plat_leads == 0:
                atype = "ZERO_PLATFORM_LEADS_WITH_CLICKS"
                akey = f"{date_str}|{campaign}|{atype}"
                tracking_note = (
                    f" CRM still captured {crm_leads} lead(s) ({valid_leads} valid), indicating a platform conversion tracking outage."
                    if crm_leads > 0
                    else " Zero CRM enquiries were recorded as well."
                )
                generated[akey] = {
                    "Alert Key": akey,
                    "Date": date_str,
                    "Campaign": campaign,
                    "Alert Type": atype,
                    "Severity": "CRITICAL",
                    "Observed Value": f"{clicks} clicks, 0 platform leads",
                    "Threshold": "Platform Leads >= 1 when Clicks > 0",
                    "Explanation": f"Campaign received {clicks} clicks (₹{spend:,} spend) on {date_str} with 0 platform-reported leads.{tracking_note}",
                    "Recommended Response": "Verify conversion pixel / Google Ads tag firing immediately and reconcile with CRM before adjusting bids.",
                    "Alert Status": "Open",
                }

            # Rule 2: Cost per Valid Lead > ₹1,200
            if valid_leads == 0 and spend > 0:
                atype = "HIGH_COST_PER_VALID_LEAD"
                akey = f"{date_str}|{campaign}|{atype}"
                generated[akey] = {
                    "Alert Key": akey,
                    "Date": date_str,
                    "Campaign": campaign,
                    "Alert Type": atype,
                    "Severity": "CRITICAL",
                    "Observed Value": f"Undefined (₹{spend:,} / 0 valid leads)",
                    "Threshold": f"<= ₹{int(ALERT_HIGH_CPVAL_THRESHOLD):,}",
                    "Explanation": f"Campaign spent ₹{spend:,} on {date_str} with 0 valid CRM leads ({crm_leads} raw CRM leads).",
                    "Recommended Response": "Audit lead quality, placements, and negative keywords; pause/cap spend only after human approval.",
                    "Alert Status": "Open",
                }
            elif valid_leads > 0:
                cp_valid = spend / valid_leads
                if cp_valid > ALERT_HIGH_CPVAL_THRESHOLD:
                    atype = "HIGH_COST_PER_VALID_LEAD"
                    akey = f"{date_str}|{campaign}|{atype}"
                    severity = "CRITICAL" if cp_valid >= 2500 else "HIGH"
                    generated[akey] = {
                        "Alert Key": akey,
                        "Date": date_str,
                        "Campaign": campaign,
                        "Alert Type": atype,
                        "Severity": severity,
                        "Observed Value": f"₹{cp_valid:,.2f}",
                        "Threshold": f"<= ₹{int(ALERT_HIGH_CPVAL_THRESHOLD):,}",
                        "Explanation": f"Daily Cost per Valid Lead reached ₹{cp_valid:,.2f} (₹{spend:,} spend / {valid_leads} valid CRM leads out of {crm_leads} CRM enquiries).",
                        "Recommended Response": "Review lead-quality filters, conversion actions, and budget allocation; escalate budget reduction for human approval.",
                        "Alert Status": "Open",
                    }

            # Rule 3: Spend > 120% of Daily Budget
            if budget > 0 and spend > (ALERT_BUDGET_OVERSPEND_RATIO * budget):
                util_pct = (spend / budget) * 100
                atype = "BUDGET_OVERSPEND_120PCT"
                akey = f"{date_str}|{campaign}|{atype}"
                generated[akey] = {
                    "Alert Key": akey,
                    "Date": date_str,
                    "Campaign": campaign,
                    "Alert Type": atype,
                    "Severity": "HIGH",
                    "Observed Value": f"₹{spend:,} ({util_pct:.1f}%)",
                    "Threshold": f"<= ₹{int(ALERT_BUDGET_OVERSPEND_RATIO * budget):,} (120.0%)",
                    "Explanation": f"Campaign spent ₹{spend:,} against a ₹{budget:,} daily budget ({util_pct:.1f}% utilisation) on {date_str}.",
                    "Recommended Response": "Check Google Ads daily pacing/overdelivery and consider lowering daily budget cap (requires human approval).",
                    "Alert Status": "Open",
                }

        # Idempotent merge with existing alerts
        existing_map: dict[str, dict[str, Any]] = {}
        if existing_alerts_df is not None and not existing_alerts_df.empty and "Alert Key" in existing_alerts_df.columns:
            for _, erow in existing_alerts_df.iterrows():
                k = str(erow["Alert Key"]).strip()
                if k:
                    existing_map[k] = {col: erow.get(col, "") for col in ALERT_COLUMNS}

        merged_rows: list[dict[str, Any]] = []
        all_keys = sorted(set(existing_map.keys()) | set(generated.keys()))
        new_count = 0
        for k in all_keys:
            if k in existing_map:
                # Preserve existing alert row & status on rerun (idempotency)
                merged_rows.append(existing_map[k])
            else:
                merged_rows.append(generated[k])
                new_count += 1

        logger.info(
            "Alerts evaluated: total=%d, new_added=%d, existing_preserved=%d",
            len(merged_rows),
            new_count,
            len(merged_rows) - new_count,
        )
        if not merged_rows:
            return pd.DataFrame(columns=ALERT_COLUMNS)
        return pd.DataFrame(merged_rows, columns=ALERT_COLUMNS).sort_values(
            ["Date", "Campaign", "Alert Type"]
        ).reset_index(drop=True)
