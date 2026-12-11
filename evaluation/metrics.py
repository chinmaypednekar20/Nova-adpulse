"""Agent accuracy, rule-validation, and provider telemetry evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import pandas as pd

from config.settings import PROJECT_ROOT, VALID_INTEREST_LABELS, VALID_LEAD_LABELS
from providers.base_provider import ProviderCallLog


FEEDBACK_COLUMNS = [
    "Lead ID",
    "Predicted Label",
    "Predicted Interest",
    "Verified Label",
    "Verified Interest",
    "Reviewer",
    "Review Timestamp",
    "Notes",
]


@dataclass
class EvaluationReport:
    total_leads_processed: int
    deterministic_invariants_passed: bool
    junk_count: int
    duplicate_count: int
    valid_count: int
    llm_messages_classified: int
    llm_schema_failures: int
    human_reviewed_count: int
    lead_classification_accuracy: str
    junk_identification_accuracy: str
    duplicate_identification_accuracy: str
    interest_classification_accuracy: str
    false_positives: int
    false_negatives: int
    manual_corrections_count: int
    recommendation_validation_failures: int
    provider_execution_failures: int
    provider_calls_total: int
    avg_provider_latency_ms: float
    prompt_versions_used: dict[str, str]


def ensure_feedback_template(feedback_path: Path | None = None) -> Path:
    """Ensure manual_feedback.csv exists with proper headers without overwriting human labels."""
    path = feedback_path or (PROJECT_ROOT / "evaluation" / "manual_feedback.csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        pd.DataFrame(columns=FEEDBACK_COLUMNS).to_csv(path, index=False)
    return path


def _safe_pct(num: int, den: int) -> str:
    if den == 0:
        return "N/A (no verified human labels)"
    return f"{(num / den) * 100:.2f}% ({num}/{den})"


def compute_evaluation_metrics(
    classified_crm: pd.DataFrame,
    provider_logs: list[ProviderCallLog],
    recommendation_validation_failures: int,
    prompt_versions_used: dict[str, str],
    feedback_path: Path | None = None,
) -> EvaluationReport:
    """Compute separated deterministic, LLM, human-reviewed, and provider metrics."""
    fb_path = ensure_feedback_template(feedback_path)

    # 1. Deterministic invariant checks (never equated to ground-truth human accuracy)
    labels_valid = classified_crm["Label"].isin(VALID_LEAD_LABELS).all()
    non_valid = classified_crm[classified_crm["Label"] != "Valid"]
    non_valid_interest_empty = (non_valid["Interest"].fillna("") == "").all()
    valid_rows = classified_crm[classified_crm["Label"] == "Valid"]
    valid_interest_ok = valid_rows["Interest"].isin(VALID_INTEREST_LABELS).all()
    reasons_ok = (classified_crm["Classification Reason"].fillna("").str.len() > 0).all()
    invariants_ok = bool(
        labels_valid and non_valid_interest_empty and valid_interest_ok and reasons_ok
    )

    llm_rows = classified_crm[
        classified_crm["Classification Method"].astype(str).str.contains("LLM", na=False)
    ]

    # 2. Human-reviewed evaluation against manual_feedback.csv (never invent 100%)
    fb_df = pd.read_csv(fb_path, dtype=str).fillna("")
    reviewed = fb_df[fb_df["Verified Label"].isin(VALID_LEAD_LABELS)].copy()

    fp = 0
    fn = 0
    manual_corrections = 0
    lead_acc = "N/A (no verified human labels)"
    junk_acc = "N/A (no verified human labels)"
    dup_acc = "N/A (no verified human labels)"
    interest_acc = "N/A (no verified human labels)"

    if not reviewed.empty:
        merged = reviewed.merge(
            classified_crm[["Lead ID", "Label", "Interest"]],
            on="Lead ID",
            how="inner",
        )
        if not merged.empty:
            pred_label = merged["Label"]
            true_label = merged["Verified Label"]
            lead_acc = _safe_pct(int((pred_label == true_label).sum()), len(merged))

            junk_subset = merged[true_label == "Junk"]
            junk_acc = _safe_pct(
                int((junk_subset["Label"] == "Junk").sum()), len(junk_subset)
            )
            dup_subset = merged[true_label == "Duplicate"]
            dup_acc = _safe_pct(
                int((dup_subset["Label"] == "Duplicate").sum()), len(dup_subset)
            )

            # False positive: predicted Valid when truly Junk/Duplicate
            fp = int(((pred_label == "Valid") & (true_label != "Valid")).sum())
            # False negative: predicted Junk/Duplicate when truly Valid
            fn = int(((pred_label != "Valid") & (true_label == "Valid")).sum())

            manual_corrections = int(
                (
                    (merged["Label"] != merged["Verified Label"])
                    | (
                        (merged["Verified Interest"] != "")
                        & (merged["Interest"].fillna("") != merged["Verified Interest"])
                    )
                ).sum()
            )

            int_subset = merged[
                (merged["Verified Label"] == "Valid")
                & (merged["Verified Interest"].isin(VALID_INTEREST_LABELS))
            ]
            interest_acc = _safe_pct(
                int((int_subset["Interest"] == int_subset["Verified Interest"]).sum()),
                len(int_subset),
            )

    # 3. Provider execution telemetry
    provider_failures = sum(1 for log in provider_logs if log.status == "failed")
    latencies = [log.latency_ms for log in provider_logs if log.latency_ms > 0]
    avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else 0.0

    return EvaluationReport(
        total_leads_processed=len(classified_crm),
        deterministic_invariants_passed=invariants_ok,
        junk_count=int((classified_crm["Label"] == "Junk").sum()),
        duplicate_count=int((classified_crm["Label"] == "Duplicate").sum()),
        valid_count=int((classified_crm["Label"] == "Valid").sum()),
        llm_messages_classified=len(llm_rows),
        llm_schema_failures=sum(
            1
            for log in provider_logs
            if log.task_name == "lead_interest_classification" and log.status == "failed"
        ),
        human_reviewed_count=len(reviewed),
        lead_classification_accuracy=lead_acc,
        junk_identification_accuracy=junk_acc,
        duplicate_identification_accuracy=dup_acc,
        interest_classification_accuracy=interest_acc,
        false_positives=fp,
        false_negatives=fn,
        manual_corrections_count=manual_corrections,
        recommendation_validation_failures=recommendation_validation_failures,
        provider_execution_failures=provider_failures,
        provider_calls_total=len(provider_logs),
        avg_provider_latency_ms=avg_lat,
        prompt_versions_used=prompt_versions_used,
    )
