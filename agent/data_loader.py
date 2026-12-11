"""Data loading, normalization, and consistency validation."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
import pandas as pd

from evaluation.validation import validate_campaign_dataframe, validate_crm_dataframe

logger = logging.getLogger(__name__)


@dataclass
class LoadedDatasets:
    campaign_df: pd.DataFrame
    crm_df: pd.DataFrame
    source_type: str  # "google_sheets" | "local_excel"
    warnings: list[str]


def _normalize_date_series(series: pd.Series) -> pd.Series:
    return pd.to_datetime(series, errors="coerce").dt.strftime("%Y-%m-%d")


def _normalize_time_series(series: pd.Series) -> pd.Series:
    def _fmt(val: object) -> str:
        if pd.isna(val):
            return ""
        s = str(val).strip()
        if len(s) >= 5 and ":" in s:
            return s[:5]
        return s

    return series.apply(_fmt)


def load_from_excel(excel_path: Path) -> LoadedDatasets:
    """Load Campaign Data and CRM Leads from local Excel workbook without altering raw values."""
    if not excel_path.exists():
        raise FileNotFoundError(f"Input workbook not found at: {excel_path}")

    campaign_df = pd.read_excel(excel_path, sheet_name="Campaign Data")
    crm_df = pd.read_excel(excel_path, sheet_name="CRM Leads", dtype={"Phone": str})
    return normalize_and_validate(campaign_df, crm_df, source_type="local_excel")


def normalize_and_validate(
    campaign_df: pd.DataFrame,
    crm_df: pd.DataFrame,
    source_type: str,
) -> LoadedDatasets:
    """Validate schemas, preserve originals, and standardize join/sort keys."""
    warnings: list[str] = []
    warnings.extend(validate_campaign_dataframe(campaign_df))
    warnings.extend(validate_crm_dataframe(crm_df))

    camp = campaign_df.copy()
    crm = crm_df.copy()

    # Preserve Phone strictly as string
    crm["Phone"] = crm["Phone"].fillna("").astype(str).str.strip()
    camp["Date"] = _normalize_date_series(camp["Date"])
    crm["Date"] = _normalize_date_series(crm["Date"])
    crm["Time"] = _normalize_time_series(crm["Time"])

    # Numeric coercion on Campaign Data
    for col in ("Daily Budget (₹)", "Impressions", "Clicks", "Cost (₹)", "Leads (platform)"):
        camp[col] = pd.to_numeric(camp[col], errors="raise").astype(int)

    for col in ("Target CPA (₹)", "Max CPC (₹)", "Search Impr. Share (%)", "Impr. Share Lost – Budget (%)", "Impr. Share Lost – Rank (%)", "Frequency"):
        if col in camp.columns:
            camp[col] = pd.to_numeric(camp[col], errors="coerce")

    # Verify Campaign <-> CRM Source naming consistency
    camp_names = set(camp["Campaign"].astype(str).str.strip())
    crm_sources = set(crm["Source"].astype(str).str.strip())
    unmatched = crm_sources - camp_names
    if unmatched:
        warnings.append(f"CRM Sources not found in Campaign Data: {sorted(unmatched)}")

    for w in warnings:
        logger.warning("Data validation warning: %s", w)

    return LoadedDatasets(
        campaign_df=camp,
        crm_df=crm,
        source_type=source_type,
        warnings=warnings,
    )
