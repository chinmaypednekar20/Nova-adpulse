"""Deterministic lead classification (Junk/Duplicate/Valid) and hybrid interest classification."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
import pandas as pd

from config.settings import (
    DUMMY_PHONES,
    GIBBERISH_NAMES,
    PROJECT_ROOT,
    VALID_COURSES,
)
from evaluation.validation import LeadClassificationBatch, load_prompt_with_version
from providers.model_router import ModelRouter

logger = logging.getLogger(__name__)

# Deterministic explicit interest patterns (applied only to Valid leads)
HOT_PATTERNS = (
    r"\bvisit the campus\b",
    r"\bcampus visit\b",
    r"\bhow to pay\b",
    r"\bpay fees?\b",
    r"\binstal?ments?\b",
    r"\bhow to apply\b",
    r"\bwant to apply\b",
    r"\bapply now\b",
    r"\bplease call\b",
    r"\bcall after\b",
    r"\bcall me\b",
    r"\bcall back\b",
)

WARM_PATTERNS = (
    r"\bfee structure\b",
    r"\bfees?\b",
    r"\bplacement\b",
    r"\bscholarship\b",
    r"\bhostel\b",
    r"\bweekend batch",
    r"\bbatches\b",
    r"\bspeciali[sz]ation",
    r"\beligibilit",
)


def clean_phone(phone_raw: object) -> str:
    """
    Clean phone number by converting to string and removing ONLY '+91', spaces, and hyphens.
    Does not strip arbitrary characters so malformed phones are caught properly.
    """
    if phone_raw is None or (isinstance(phone_raw, float) and pd.isna(phone_raw)):
        return ""
    s = str(phone_raw).strip()
    if s.endswith(".0") and s[:-2].replace("+", "").replace("-", "").replace(" ", "").isdigit():
        s = s[:-2]
    return s.replace("+91", "").replace(" ", "").replace("-", "")


def is_valid_indian_mobile(cleaned_phone: str) -> bool:
    """Must be exactly 10 digits starting with 6, 7, 8, or 9."""
    return bool(re.fullmatch(r"[6-9]\d{9}", cleaned_phone))


def is_dummy_phone(cleaned_phone: str) -> bool:
    """Check known dummy numbers and single-digit repeated numbers (e.g., 8888888888)."""
    if cleaned_phone in DUMMY_PHONES:
        return True
    if len(cleaned_phone) == 10 and len(set(cleaned_phone)) == 1:
        return True
    return False


def is_gibberish_name(name_raw: object) -> bool:
    """Identify test/placeholder/gibberish name entries."""
    if name_raw is None or (isinstance(name_raw, float) and pd.isna(name_raw)):
        return True
    name = re.sub(r"\s+", " ", str(name_raw).strip().lower())
    if not name or name in GIBBERISH_NAMES:
        return True
    alpha_only = re.sub(r"[^a-z]", "", name)
    if len(alpha_only) < 2:
        return True
    # Single repeated character like "aaaa"
    if len(set(alpha_only)) == 1:
        return True
    return False


def _deterministic_interest(message: str) -> tuple[str, str, float, bool] | None:
    """
    Classify clear deterministic cases for Valid leads.
    Returns (interest, reason, confidence, manual_review) or None if ambiguous/contextual.
    """
    msg = (message or "").strip()
    if not msg:
        return "Cold", "No message provided by lead.", 1.0, False

    lower = msg.lower()
    for pat in HOT_PATTERNS:
        if re.search(pat, lower):
            return "Hot", f"Explicit immediate next-step intent matched ('{msg}').", 0.98, False

    for pat in WARM_PATTERNS:
        if re.search(pat, lower):
            return "Warm", f"Explicit admission research question matched ('{msg}').", 0.95, False

    return None


def _heuristic_fallback_interest(message: str) -> tuple[str, str, float, bool]:
    """Safe deterministic fallback ONLY when all AI providers fail on an ambiguous message."""
    lower = (message or "").strip().lower()
    if any(k in lower for k in ("admission", "process", "mah-cet", "cet", "cat", "exam", "cutoff", "criteria")):
        return (
            "Warm",
            f"Contextual admission/eligibility inquiry ('{message}') classified via fallback.",
            0.78,
            True,
        )
    return (
        "Cold",
        f"Ambiguous message ('{message}') without clear conversion signal; flagged for review.",
        0.55,
        True,
    )


class LeadClassifier:
    """Classifies all CRM leads deterministically for Label and hybrid (rules + LLM) for Interest."""

    def __init__(
        self,
        model_router: ModelRouter | None = None,
        prompt_path: Path | None = None,
    ) -> None:
        self.model_router = model_router
        self.prompt_path = prompt_path or (PROJECT_ROOT / "prompts" / "lead_analysis.txt")
        self.prompt_text, self.prompt_version = load_prompt_with_version(self.prompt_path)

    def classify(self, crm_df: pd.DataFrame) -> pd.DataFrame:
        """
        Process CRM Leads chronologically (Date, Time, Lead ID) for Junk -> Duplicate -> Valid,
        assign Interest to Valid leads only, and return dataframe in original row order
        with the 7 classification columns appended.
        """
        df = crm_df.copy()
        df["_orig_idx"] = range(len(df))
        df["_sort_date"] = pd.to_datetime(df["Date"], errors="coerce")
        df["_sort_time"] = df["Time"].fillna("").astype(str)
        df["_sort_id"] = df["Lead ID"].astype(str)

        ordered = df.sort_values(["_sort_date", "_sort_time", "_sort_id"], kind="mergesort").copy()

        seen_phones: dict[str, str] = {}  # cleaned_phone -> first Lead ID
        records: list[dict[str, Any]] = []
        ambiguous_messages: set[str] = set()

        for _, row in ordered.iterrows():
            lead_id = str(row["Lead ID"])
            c_phone = clean_phone(row["Phone"])
            name_val = "" if pd.isna(row["Name"]) else str(row["Name"]).strip()
            course_val = "" if pd.isna(row["Course Interested"]) else str(row["Course Interested"]).strip()
            msg_val = "" if pd.isna(row["Message"]) else str(row["Message"]).strip()

            label = ""
            interest = ""
            reason = ""
            method = "Rule-Deterministic"
            confidence = 1.0
            manual_review = False

            # Step 1: Junk checks (strict priority order)
            if not is_valid_indian_mobile(c_phone):
                label = "Junk"
                reason = f"INVALID_PHONE: Cleaned phone '{c_phone or 'EMPTY'}' is not a valid 10-digit Indian mobile number starting with 6-9."
            elif is_dummy_phone(c_phone):
                label = "Junk"
                reason = f"DUMMY_PHONE: Phone '{c_phone}' matches dummy/repeating-digit pattern."
            elif is_gibberish_name(name_val):
                label = "Junk"
                reason = f"GIBBERISH_NAME: Name '{name_val}' is a test or meaningless placeholder entry."
            elif course_val not in VALID_COURSES:
                label = "Junk"
                reason = f"UNRELATED_COURSE: Course '{course_val}' is outside MBA, PGDM, or Executive MBA."
            # Step 2: Duplicate check (chronological across all sources)
            elif c_phone in seen_phones:
                label = "Duplicate"
                first_id = seen_phones[c_phone]
                reason = f"DUPLICATE_PHONE: Phone '{c_phone}' already recorded in earlier lead {first_id}."
            # Step 3: Valid
            else:
                seen_phones[c_phone] = lead_id
                label = "Valid"

                # Flag ambiguous single-word names on Valid leads for manual check
                if len(name_val.split()) < 2:
                    manual_review = True

                det = _deterministic_interest(msg_val)
                if det is not None:
                    interest, int_reason, confidence, det_review = det
                    reason = f"VALID_LEAD | {int_reason}"
                    manual_review = manual_review or det_review
                else:
                    ambiguous_messages.add(msg_val)
                    interest = "__PENDING_LLM__"
                    reason = "VALID_LEAD | Pending contextual message interpretation."

            records.append(
                {
                    "_orig_idx": row["_orig_idx"],
                    "Cleaned Phone": c_phone,
                    "Label": label,
                    "Interest": interest,
                    "Classification Reason": reason,
                    "Classification Method": method,
                    "Confidence": confidence,
                    "Manual Review Required": manual_review,
                    "_msg_val": msg_val,
                }
            )

        # Resolve ambiguous messages via LLM (deduplicated batch)
        llm_results: dict[str, tuple[str, str, float, bool, str]] = {}
        if ambiguous_messages:
            llm_results = self._classify_ambiguous_messages(sorted(ambiguous_messages))

        for rec in records:
            if rec["Interest"] == "__PENDING_LLM__":
                msg_val = rec["_msg_val"]
                interest, int_reason, conf, rev, method_str = llm_results[msg_val]
                rec["Interest"] = interest
                rec["Classification Reason"] = f"VALID_LEAD | {int_reason}"
                rec["Confidence"] = conf
                rec["Manual Review Required"] = rec["Manual Review Required"] or rev
                rec["Classification Method"] = method_str

        res_df = pd.DataFrame(records).sort_values("_orig_idx")
        out = crm_df.copy()
        for col in (
            "Cleaned Phone",
            "Label",
            "Interest",
            "Classification Reason",
            "Classification Method",
            "Confidence",
            "Manual Review Required",
        ):
            out[col] = res_df[col].values
        return out

    def _classify_ambiguous_messages(
        self, messages: list[str]
    ) -> dict[str, tuple[str, str, float, bool, str]]:
        """Send unique ambiguous messages to ModelRouter with schema validation and fallback."""
        resolved: dict[str, tuple[str, str, float, bool, str]] = {}
        if self.model_router is not None:
            user_prompt = (
                "Classify the following unique lead messages for Nova Institute of Management:\n"
                + json.dumps({"messages": messages}, ensure_ascii=False, indent=2)
            )
            try:
                validated, provider_used, model_used = self.model_router.generate_structured(
                    task_name="lead_interest_classification",
                    system_prompt=self.prompt_text,
                    user_prompt=user_prompt,
                    prompt_version=self.prompt_version,
                    validator=lambda d: LeadClassificationBatch.model_validate(d),
                )
                by_msg = {item.message.strip(): item for item in validated.classifications}
                for msg in messages:
                    item = by_msg.get(msg.strip())
                    if item is not None:
                        resolved[msg] = (
                            item.interest,
                            item.reason,
                            round(float(item.confidence), 2),
                            bool(item.manual_review_required),
                            f"LLM ({provider_used}:{model_used})",
                        )
            except Exception as exc:
                logger.error("LLM interest classification failed, using deterministic fallback: %s", exc)

        # Fill any missing messages via safe deterministic fallback
        for msg in messages:
            if msg not in resolved:
                interest, reason, conf, rev = _heuristic_fallback_interest(msg)
                resolved[msg] = (interest, reason, conf, rev, "Rule-Fallback (Manual Review)")

        return resolved
