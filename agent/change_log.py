"""Idempotent Change Log tracking recommended vs. approved vs. applied actions."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any
import pandas as pd

logger = logging.getLogger(__name__)

CHANGE_LOG_COLUMNS = [
    "Change ID",
    "Timestamp",
    "Campaign",
    "Previous Setting",
    "Proposed Setting",
    "Change Percentage",
    "Reason",
    "Approval Status",
    "Reviewer",
    "Review Timestamp",
    "Application Status",
]


def _make_change_id(campaign: str, prev_setting: str, prop_setting: str) -> str:
    raw = f"{campaign}|{prev_setting}|{prop_setting}".encode("utf-8")
    return "CHG-" + hashlib.sha256(raw).hexdigest()[:8].upper()


class ChangeLogManager:
    """Maintains an auditable, idempotent Change Log before any action is applied."""

    def update_change_log(
        self,
        change_requests: list[dict[str, Any]],
        existing_log_df: pd.DataFrame | None = None,
        run_timestamp: str | None = None,
    ) -> pd.DataFrame:
        """
        Record every recommendation into Change Log.
        Preserves existing Approval Status / Reviewer / Review Timestamp / Application Status
        for matching Change IDs on reruns so approved/applied history is never corrupted.
        """
        ts = run_timestamp or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        existing_by_id: dict[str, dict[str, Any]] = {}
        ordered_ids: list[str] = []
        if existing_log_df is not None and not existing_log_df.empty and "Change ID" in existing_log_df.columns:
            for _, row in existing_log_df.iterrows():
                cid = str(row["Change ID"]).strip()
                if cid:
                    existing_by_id[cid] = {col: row.get(col, "") for col in CHANGE_LOG_COLUMNS}
                    ordered_ids.append(cid)

        added = 0
        for req in change_requests:
            cid = _make_change_id(
                req["Campaign"], req["Previous Setting"], req["Proposed Setting"]
            )
            if cid in existing_by_id:
                # Keep human review decisions & application status intact on reruns
                continue

            ordered_ids.append(cid)
            existing_by_id[cid] = {
                "Change ID": cid,
                "Timestamp": ts,
                "Campaign": req["Campaign"],
                "Previous Setting": req["Previous Setting"],
                "Proposed Setting": req["Proposed Setting"],
                "Change Percentage": req["Change Percentage"],
                "Reason": req["Reason"],
                "Approval Status": req["Approval Status"],
                "Reviewer": "",
                "Review Timestamp": "",
                "Application Status": "Not Applied",
            }
            added += 1

        rows = [existing_by_id[cid] for cid in ordered_ids]
        logger.info("Change Log updated: total=%d, newly_logged=%d", len(rows), added)
        return pd.DataFrame(rows, columns=CHANGE_LOG_COLUMNS)
