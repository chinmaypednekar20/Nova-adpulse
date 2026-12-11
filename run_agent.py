"""Single-click CLI entrypoint for the Digital Udaan AI Campaign Automation Agent."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from agent.orchestrator import AgentOrchestrator
from config.settings import PROJECT_ROOT, get_settings


def _configure_logging(log_level: str) -> Path:
    log_path = PROJECT_ROOT / "reports" / "agent_execution.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format=fmt,
        handlers=[
            logging.FileHandler(log_path, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return log_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Nova Institute AI Campaign Analytics & Automation Agent."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip Google Sheets API sync and write only the local Excel mirror.",
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Run deterministic pipeline without calling external/local LLM providers.",
    )
    args = parser.parse_args()

    settings = get_settings()
    log_path = _configure_logging(settings.log_level)

    orchestrator = AgentOrchestrator(
        settings=settings,
        use_ai=not args.no_ai,
        sync_google_sheets=not args.offline,
    )
    result = orchestrator.run()

    ov = result.summary.overall
    print("\n" + "=" * 72)
    print("DIGITAL UDAAN AI AUTOMATION AGENT — EXECUTION SUMMARY")
    print("=" * 72)
    print(f"Run Timestamp      : {result.run_timestamp}")
    print(f"Data Source        : {result.source_type}")
    print(f"Total Spend        : INR {ov['total_spend']:,} / INR {ov['total_allocated_budget']:,} ({ov['budget_utilisation_pct']}%)")
    print(f"CRM Leads          : {ov['crm_enquiries']} total -> {ov['valid_leads']} Valid | {ov['junk_leads']} Junk | {ov['duplicate_leads']} Duplicate")
    print(f"Interest Split     : {ov['hot_leads']} Hot | {ov['warm_leads']} Warm | {ov['cold_leads']} Cold")
    print(f"Daily Valid Avg    : {ov['daily_valid_lead_avg']}/day (Target >= 25/day -> {'MET' if ov['meets_daily_lead_target'] else 'MISSED'})")
    print(f"Cost / Valid Lead  : INR {ov['cost_per_valid_lead']} (Target <= INR 800 -> {'MET' if ov['meets_cpl_target'] else 'MISSED'})")
    print(f"Alerts Active      : {len(result.alerts_df)}")
    print(f"Change Log Entries : {len(result.change_log_df)}")
    print(f"Local Excel Report : {result.output_excel_path}")
    print(f"Google Sheet URL   : {result.spreadsheet_url or 'Not synced (configure credentials/ & .env for live sync)'}")
    print(f"Execution Log      : {log_path}")
    print("-" * 72)
    print(f"WhatsApp Client Update ({result.client_update.line_count} lines | {result.client_update.provider}:{result.client_update.model}):")
    print(result.client_update.message)
    print("=" * 72 + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
