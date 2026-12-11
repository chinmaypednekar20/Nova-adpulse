"""End-to-end 13-step AI Automation Orchestrator."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import pandas as pd

from agent.alert_manager import AlertManager
from agent.bid_recommender import BidRecommender
from agent.campaign_analyser import CampaignAnalysisSummary, CampaignAnalyser
from agent.change_log import ChangeLogManager
from agent.client_report import ClientReportGenerator, ClientUpdateResult
from agent.data_loader import LoadedDatasets, load_from_excel, normalize_and_validate
from agent.lead_classifier import LeadClassifier
from config.settings import PROJECT_ROOT, Settings
from evaluation.metrics import EvaluationReport, compute_evaluation_metrics
from integrations.google_sheets import GoogleSheetsReporter
from integrations.workbook_builder import build_excel_report
from providers.model_router import ModelRouter

logger = logging.getLogger(__name__)


@dataclass
class AgentRunResult:
    run_timestamp: str
    source_type: str
    spreadsheet_url: str | None
    output_excel_path: Path
    summary: CampaignAnalysisSummary
    classified_crm_df: pd.DataFrame
    suggestions_df: pd.DataFrame
    alerts_df: pd.DataFrame
    change_log_df: pd.DataFrame
    client_update: ClientUpdateResult
    eval_report: EvaluationReport
    summary_json_path: Path


class AgentOrchestrator:
    """Executes the full Digital Udaan campaign analytics & automation pipeline in one trigger."""

    def __init__(
        self,
        settings: Settings,
        model_router: ModelRouter | None = None,
        use_ai: bool = True,
        sync_google_sheets: bool = True,
    ) -> None:
        self.settings = settings
        self.use_ai = use_ai
        self.sync_google_sheets = sync_google_sheets
        self.model_router = model_router if model_router is not None else (
            ModelRouter(settings) if use_ai else None
        )

    def run(self) -> AgentRunResult:
        run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        logger.info("=== Starting Digital Udaan AI Agent Run (%s) ===", run_ts)
        logger.info("Safe config: %s", self.settings.safe_summary())

        if self.model_router is not None:
            self.model_router.verify_available_providers()

        sheets = GoogleSheetsReporter(self.settings)
        sheets_ready = self.sync_google_sheets and sheets.is_configured()
        spreadsheet_url: str | None = None

        existing_alerts_df: pd.DataFrame | None = None
        existing_change_log_df: pd.DataFrame | None = None

        # Step 1 & 2: Read Google Sheets (if configured) or local Excel & validate input
        loaded: LoadedDatasets | None = None
        if sheets_ready:
            try:
                spreadsheet_url = sheets.connect()
                gs_camp = sheets.read_tab_dataframe("Campaign Data")
                gs_crm = sheets.read_tab_dataframe("CRM Leads")
                existing_alerts_df = sheets.read_tab_dataframe("Alerts")
                existing_change_log_df = sheets.read_tab_dataframe("Change Log")
                if gs_camp is not None and not gs_camp.empty and gs_crm is not None and not gs_crm.empty:
                    # Keep only the 10 original CRM columns before re-evaluating
                    orig_crm_cols = [
                        "Lead ID", "Date", "Time", "Source", "Name",
                        "Phone", "Email", "City", "Course Interested", "Message",
                    ]
                    if all(c in gs_crm.columns for c in orig_crm_cols):
                        loaded = normalize_and_validate(
                            gs_camp, gs_crm[orig_crm_cols], source_type="google_sheets"
                        )
            except Exception as exc:
                logger.warning("Google Sheets read/connect fallback to local Excel: %s", exc)
                sheets_ready = False
                spreadsheet_url = None

        if loaded is None:
            loaded = load_from_excel(self.settings.input_excel_path)
            # Load prior offline Alerts / Change Log if output workbook exists (local idempotency)
            if self.settings.output_excel_path.exists():
                try:
                    xl = pd.ExcelFile(self.settings.output_excel_path)
                    if existing_alerts_df is None and "Alerts" in xl.sheet_names:
                        existing_alerts_df = pd.read_excel(xl, sheet_name="Alerts")
                    if existing_change_log_df is None and "Change Log" in xl.sheet_names:
                        existing_change_log_df = pd.read_excel(xl, sheet_name="Change Log")
                except Exception as exc:
                    logger.warning("Could not read prior offline workbook for idempotency: %s", exc)

        # Step 3 & 4: Clean CRM records and classify Lead Label + Interest
        lead_classifier = LeadClassifier(model_router=self.model_router)
        classified_crm_df = lead_classifier.classify(loaded.crm_df)

        # Step 5: Analyse campaign performance
        analyser = CampaignAnalyser(model_router=self.model_router)
        summary = analyser.analyse(loaded.campaign_df, classified_crm_df)

        # Step 6 & 11: Identify anomalies and evaluate idempotent daily alerts
        alert_manager = AlertManager()
        alerts_df = alert_manager.evaluate_daily_alerts(
            loaded.campaign_df,
            classified_crm_df,
            existing_alerts_df=existing_alerts_df,
        )

        # Step 7 & 8: Generate bidding recommendations and validate agency rules
        recommender = BidRecommender(model_router=self.model_router)
        rec_result = recommender.recommend(
            campaign_rows=summary.campaign_rows,
            week_comparison=summary.week_comparison,
            alerts_df=alerts_df,
        )

        # Step 10: Update Change Log idempotently
        change_log_mgr = ChangeLogManager()
        change_log_df = change_log_mgr.update_change_log(
            change_requests=rec_result.change_requests,
            existing_log_df=existing_change_log_df,
            run_timestamp=run_ts,
        )

        # Step 12: Generate <= 6 line WhatsApp client update
        client_reporter = ClientReportGenerator(model_router=self.model_router)
        client_update = client_reporter.generate_whatsapp_update(
            overall=summary.overall,
            campaign_rows=summary.campaign_rows,
            alerts_count=len(alerts_df),
        )

        # Step 13: Record model execution & evaluation metrics
        prompt_versions = {
            "lead_analysis": lead_classifier.prompt_version,
            "campaign_analysis": analyser.prompt_version,
            "bid_recommendation": recommender.prompt_version,
            "client_update": client_reporter.prompt_version,
        }
        provider_logs = self.model_router.call_logs if self.model_router else []
        eval_report = compute_evaluation_metrics(
            classified_crm=classified_crm_df,
            provider_logs=provider_logs,
            recommendation_validation_failures=rec_result.validation_failures,
            prompt_versions_used=prompt_versions,
        )

        # Step 9: Write outputs to Google Sheets (if configured) and local Excel mirror
        excel_path = build_excel_report(
            output_path=self.settings.output_excel_path,
            campaign_df=loaded.campaign_df,
            classified_crm_df=classified_crm_df,
            summary=summary,
            suggestions_df=rec_result.suggestions_df,
            alerts_df=alerts_df,
            change_log_df=change_log_df,
            client_update=client_update,
            eval_report=eval_report,
            run_timestamp=run_ts,
        )
        logger.info("Local Excel report written: %s", excel_path)

        if sheets_ready:
            try:
                spreadsheet_url = sheets.write_all_tabs(
                    campaign_df=loaded.campaign_df,
                    classified_crm_df=classified_crm_df,
                    summary=summary,
                    suggestions_df=rec_result.suggestions_df,
                    alerts_df=alerts_df,
                    change_log_df=change_log_df,
                    client_update=client_update,
                    eval_report=eval_report,
                    run_timestamp=run_ts,
                )
                logger.info("Google Sheets report updated: %s", spreadsheet_url)
            except Exception as exc:
                logger.error("Failed writing to Google Sheets: %s", exc)
                spreadsheet_url = None

        # Persist non-PII execution snapshot JSON next to output report
        summary_json_path = self.settings.output_excel_path.parent / "last_run_summary.json"
        summary_json_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot: dict[str, Any] = {
            "run_timestamp": run_ts,
            "source_type": loaded.source_type,
            "spreadsheet_url": spreadsheet_url,
            "output_excel_path": str(excel_path),
            "overall": summary.overall,
            "campaigns": summary.campaign_rows,
            "daily": summary.daily_rows,
            "week_comparison": summary.week_comparison,
            "reconciliation_by_campaign": summary.reconciliation_by_campaign,
            "alerts_count": len(alerts_df),
            "alerts_by_type": alerts_df["Alert Type"].value_counts().to_dict() if not alerts_df.empty else {},
            "bid_suggestions": rec_result.suggestions_df.to_dict(orient="records"),
            "whatsapp_update": asdict(client_update),
            "ai_narrative": summary.ai_narrative.model_dump(),
            "evaluation": asdict(eval_report),
            "provider_call_logs": [asdict(l) for l in provider_logs],
        }
        summary_json_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info("=== Agent Run Completed Successfully ===")

        return AgentRunResult(
            run_timestamp=run_ts,
            source_type=loaded.source_type,
            spreadsheet_url=spreadsheet_url,
            output_excel_path=excel_path,
            summary=summary,
            classified_crm_df=classified_crm_df,
            suggestions_df=rec_result.suggestions_df,
            alerts_df=alerts_df,
            change_log_df=change_log_df,
            client_update=client_update,
            eval_report=eval_report,
            summary_json_path=summary_json_path,
        )
