"""Schema validation, input data checks, and mandatory agency rule enforcement."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
import pandas as pd
from pydantic import BaseModel, Field, field_validator

from config.settings import AUTO_APPROVAL_MAX_PCT


class LeadClassificationItem(BaseModel):
    message: str
    interest: Literal["Hot", "Warm", "Cold"]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1)
    manual_review_required: bool = False


class LeadClassificationBatch(BaseModel):
    classifications: list[LeadClassificationItem] = Field(min_length=1)


class CampaignAnalysisOutput(BaseModel):
    executive_summary: str = Field(min_length=10)
    key_observations: list[str] = Field(min_length=1)
    reconciliation_notes: str = Field(min_length=10)


class BidRecommendationItem(BaseModel):
    campaign: str = Field(min_length=1)
    recommended_action: str = Field(min_length=3)
    reasoning: str = Field(min_length=10)
    expected_benefit: str = Field(min_length=5)
    risk: str = Field(min_length=5)


class BidRecommendationBatch(BaseModel):
    recommendations: list[BidRecommendationItem] = Field(min_length=4, max_length=4)


class WhatsAppUpdateOutput(BaseModel):
    whatsapp_message: str = Field(min_length=20)

    @field_validator("whatsapp_message")
    @classmethod
    def check_max_six_lines(cls, v: str) -> str:
        lines = [ln for ln in v.strip().splitlines()]
        if len(lines) > 6:
            raise ValueError(f"WhatsApp message exceeds 6 lines (got {len(lines)}).")
        return "\n".join(lines)


REQUIRED_CAMPAIGN_COLUMNS = [
    "Date",
    "Platform",
    "Campaign",
    "Bid Strategy",
    "Daily Budget (₹)",
    "Impressions",
    "Clicks",
    "Cost (₹)",
    "Leads (platform)",
]

REQUIRED_CRM_COLUMNS = [
    "Lead ID",
    "Date",
    "Time",
    "Source",
    "Name",
    "Phone",
    "Email",
    "City",
    "Course Interested",
    "Message",
]


def validate_campaign_dataframe(df: pd.DataFrame) -> list[str]:
    """Validate Campaign Data schema and numeric invariants. Returns warning notes."""
    missing = [c for c in REQUIRED_CAMPAIGN_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Campaign Data missing required columns: {missing}")
    if df.empty:
        raise ValueError("Campaign Data worksheet is empty.")

    warnings: list[str] = []
    for col in ("Daily Budget (₹)", "Impressions", "Clicks", "Cost (₹)", "Leads (platform)"):
        if (pd.to_numeric(df[col], errors="coerce") < 0).any():
            raise ValueError(f"Campaign Data contains negative values in '{col}'.")

    if len(df) != 56:
        warnings.append(f"Expected 56 Campaign Data rows, found {len(df)}.")
    return warnings


def validate_crm_dataframe(df: pd.DataFrame) -> list[str]:
    """Validate CRM Leads schema and invariants. Returns warning notes."""
    missing = [c for c in REQUIRED_CRM_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"CRM Leads missing required columns: {missing}")
    if df.empty:
        raise ValueError("CRM Leads worksheet is empty.")

    warnings: list[str] = []
    if df["Lead ID"].duplicated().any():
        warnings.append("Duplicate Lead IDs detected in CRM Leads.")
    if len(df) != 436:
        warnings.append(f"Expected 436 CRM Leads rows, found {len(df)}.")
    return warnings


def validate_recommendation_against_agency_rules(
    change_type: str,
    change_pct: float | None,
    touches_ad_copy: bool = False,
) -> tuple[bool, str, str]:
    """
    Enforce mandatory Digital Udaan agency rules:
    - Ad copy/creatives can NEVER be edited by AI (only human recommendation allowed).
    - Campaign pause ALWAYS requires human approval.
    - Any budget change ALWAYS requires human approval.
    - Bid/target change <= 5% (up or down) can be auto-approved.
    - Bid/target change > 5% requires human approval.

    Returns: (requires_human_approval, approval_requirement_label, recommendation_status)
    """
    ctype = change_type.strip().lower()
    if touches_ad_copy or ctype == "ad_copy_edit":
        raise ValueError("Agency rule violation: AI must never edit ad text or creatives.")

    if ctype in ("pause", "budget_change", "strategy_change"):
        return True, "Human Approval Required", "Awaiting human approval"

    if ctype == "bid_or_target_change":
        if change_pct is None:
            return True, "Human Approval Required", "Awaiting human approval"
        if abs(change_pct) <= AUTO_APPROVAL_MAX_PCT:
            return False, "Auto-Approval Eligible (<=5%)", "Eligible for auto-approval"
        return True, "Human Approval Required (>5%)", "Awaiting human approval"

    # Creative/conversion review or audit-only recommendations require human review
    return True, "Human Review Required", "Awaiting human approval"


def load_prompt_with_version(prompt_path: Path) -> tuple[str, str]:
    """Read a prompt file and extract its PROMPT_VERSION header."""
    raw = prompt_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    version = "unknown"
    body_lines = []
    for line in lines:
        if line.startswith("# PROMPT_VERSION:"):
            version = line.split(":", 1)[1].strip()
        else:
            body_lines.append(line)
    return "\n".join(body_lines).strip(), version
