"""Shared spreadsheet schema/formula builder and offline Excel report generator."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
import pandas as pd
import openpyxl
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from agent.campaign_analyser import CampaignAnalysisSummary
from agent.client_report import ClientUpdateResult
from config.settings import DAILY_VALID_LEAD_TARGET, MAX_COST_PER_VALID_LEAD
from evaluation.metrics import EvaluationReport


SUMMARY_HEADERS = [
    "Campaign",
    "Platform",
    "Bid Strategy",
    "Daily Budget (₹)",
    "Allocated Budget (₹)",
    "Total Impressions",
    "Total Clicks",
    "CTR (%)",
    "Total Spend (₹)",
    "Average CPC (₹)",
    "Platform-Reported Leads",
    "CRM Enquiries",
    "Valid Leads",
    "Junk Leads",
    "Duplicate Leads",
    "Hot Leads",
    "Warm Leads",
    "Cold Leads",
    "Cost per Platform Lead (₹)",
    "Cost per Valid Lead (₹)",
    "Budget Utilisation (%)",
    "Daily Valid-Lead Average",
    "Client Target Achievement",
]

DAILY_TREND_HEADERS = [
    "Date",
    "Daily Spend (₹)",
    "Daily Platform Leads",
    "Daily Valid CRM Leads",
    "Daily Junk Leads",
    "Daily Duplicate Leads",
    "Hot Leads",
    "Warm Leads",
    "Cold Leads",
    "Daily Cost per Valid Lead (₹)",
    "25-Valid-Lead Target",
    "Platform vs CRM Gap (CRM - Platform)",
]


def _parse_iso_date(val: Any) -> date | Any:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    try:
        return datetime.strptime(str(val)[:10], "%Y-%m-%d").date()
    except Exception:
        return val


def build_summary_rows_with_formulas(
    campaign_rows: list[dict[str, Any]],
    camp_end_row: int,
    crm_end_row: int,
    daily_end_row: int,
) -> list[list[Any]]:
    """Build Summary tab header, per-campaign formula rows, total row, and reconciliation block."""
    rows: list[list[Any]] = [SUMMARY_HEADERS]
    num_camps = len(campaign_rows)
    total_row = 2 + num_camps

    for idx, c in enumerate(campaign_rows):
        r = 2 + idx
        rows.append(
            [
                c["Campaign"],
                c["Platform"],
                c["Bid Strategy"],
                f"=AVERAGEIFS('Campaign Data'!$G$2:$G${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f"=SUMIFS('Campaign Data'!$G$2:$G${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f"=SUMIFS('Campaign Data'!$H$2:$H${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f"=SUMIFS('Campaign Data'!$I$2:$I${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f"=IFERROR(G{r}/F{r}*100,0)",
                f"=SUMIFS('Campaign Data'!$J$2:$J${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f'=IFERROR(I{r}/G{r},"N/A")',
                f"=SUMIFS('Campaign Data'!$K$2:$K${camp_end_row},'Campaign Data'!$C$2:$C${camp_end_row},$A{r})",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r})",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\")",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Junk\")",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Duplicate\")",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Hot\")",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Warm\")",
                f"=COUNTIFS('CRM Leads'!$D$2:$D${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Cold\")",
                f'=IFERROR(I{r}/K{r},"N/A")',
                f'=IFERROR(I{r}/M{r},"N/A")',
                f"=IFERROR(I{r}/E{r}*100,0)",
                f"=IFERROR(M{r}/COUNTIFS('Campaign Data'!$C$2:$C${camp_end_row},$A{r}),0)",
                f'=IF(M{r}=0,"Missed (0 Valid)",IF(T{r}<={int(MAX_COST_PER_VALID_LEAD)},"CPL <= ₹800 Met","CPL > ₹800 Missed"))',
            ]
        )

    last_c_row = total_row - 1
    rows.append(
        [
            "Total / Overall",
            "All Platforms",
            "Mixed Strategies",
            f"=SUM(D2:D{last_c_row})",
            f"=SUM(E2:E{last_c_row})",
            f"=SUM(F2:F{last_c_row})",
            f"=SUM(G2:G{last_c_row})",
            f"=IFERROR(G{total_row}/F{total_row}*100,0)",
            f"=SUM(I2:I{last_c_row})",
            f'=IFERROR(I{total_row}/G{total_row},"N/A")',
            f"=SUM(K2:K{last_c_row})",
            f"=SUM(L2:L{last_c_row})",
            f"=SUM(M2:M{last_c_row})",
            f"=SUM(N2:N{last_c_row})",
            f"=SUM(O2:O{last_c_row})",
            f"=SUM(P2:P{last_c_row})",
            f"=SUM(Q2:Q{last_c_row})",
            f"=SUM(R2:R{last_c_row})",
            f'=IFERROR(I{total_row}/K{total_row},"N/A")',
            f'=IFERROR(I{total_row}/M{total_row},"N/A")',
            f"=IFERROR(I{total_row}/E{total_row}*100,0)",
            f"=IFERROR(M{total_row}/COUNTA('Daily Trend'!$A$2:$A${daily_end_row}),0)",
            f'=IF(AND(V{total_row}>={DAILY_VALID_LEAD_TARGET},T{total_row}<={int(MAX_COST_PER_VALID_LEAD)}),"Both Objectives Met",IF(V{total_row}<{DAILY_VALID_LEAD_TARGET},IF(T{total_row}<={int(MAX_COST_PER_VALID_LEAD)},"Daily Volume Missed | CPL Met","Both Objectives Missed"),"Daily Volume Met | CPL Missed"))',
        ]
    )

    # Blank spacer + Client Objectives Evaluation
    rows.append([])
    rows.append(["Client Objectives Independent Evaluation", "Target", "Observed (Formula)", "Status", "Notes"])
    rows.append(
        [
            "Objective 1: Daily Valid Leads",
            f">= {DAILY_VALID_LEAD_TARGET} / day",
            f"=V{total_row}",
            f'=IF(V{total_row}>={DAILY_VALID_LEAD_TARGET},"ACHIEVED","MISSED")',
            f"=CONCATENATE(COUNTIF('Daily Trend'!$D$2:$D${daily_end_row},\">={DAILY_VALID_LEAD_TARGET}\"),\" of \",COUNTA('Daily Trend'!$A$2:$A${daily_end_row}),\" days reached >=25 valid leads\")",
        ]
    )
    rows.append(
        [
            "Objective 2: Cost per Valid Lead",
            f"<= ₹{int(MAX_COST_PER_VALID_LEAD)}",
            f"=T{total_row}",
            f'=IF(T{total_row}<={int(MAX_COST_PER_VALID_LEAD)},"ACHIEVED","MISSED")',
            "Evaluated using Total Spend / Valid CRM Leads (never Platform Leads)",
        ]
    )

    # Platform vs CRM Reconciliation Section
    rows.append([])
    rows.append(
        [
            "Platform vs. CRM Lead Reconciliation",
            "Platform Leads",
            "CRM Enquiries",
            "Difference (CRM - Platform)",
            "Valid CRM Leads",
            "Drop-off (Platform - Valid CRM)",
            "Reconciliation Explanation",
        ]
    )
    notes_map = {
        "Google Search – Brand": "+8 CRM vs platform: Nov 26 tracking outage recorded 0 platform leads vs 8 CRM leads (multi-touch/direct brand recall).",
        "Google Search – MBA Admissions": "+3 CRM vs platform: Nov 26 tracking outage recorded 0 platform leads vs 3 CRM leads.",
        "Google Performance Max": "-160 CRM vs platform: Severe platform over-counting vs CRM (likely low-intent micro-conversions, bots, or form drop-off); 66/114 CRM leads were Junk. Cannot isolate placement split without Google Ads asset/placement report.",
        "Meta Lead Form": "0 discrepancy: Native Meta Instant Forms sync directly to CRM (135 = 135), though 26 were Junk and 13 Duplicate.",
    }
    for idx, c in enumerate(campaign_rows):
        r = 2 + idx
        rec_r = len(rows) + 1
        rows.append(
            [
                c["Campaign"],
                f"=K{r}",
                f"=L{r}",
                f"=C{rec_r}-B{rec_r}",
                f"=M{r}",
                f"=B{rec_r}-E{rec_r}",
                notes_map.get(c["Campaign"], "Compare platform conversion pixel vs CRM webhook timestamps."),
            ]
        )
    rows.append(
        [
            "Total Reconciliation",
            f"=K{total_row}",
            f"=L{total_row}",
            f"=L{total_row}-K{total_row}",
            f"=M{total_row}",
            f"=K{total_row}-M{total_row}",
            "Never substitute platform-reported leads for Valid CRM Leads.",
        ]
    )
    return rows


def build_daily_trend_rows_with_formulas(
    daily_dates: list[Any],
    camp_end_row: int,
    crm_end_row: int,
) -> list[list[Any]]:
    """Build Daily Trend tab with date rows, live formulas, and Totals row."""
    rows: list[list[Any]] = [DAILY_TREND_HEADERS]
    for idx, d_val in enumerate(daily_dates):
        r = 2 + idx
        rows.append(
            [
                d_val,
                f"=SUMIFS('Campaign Data'!$J$2:$J${camp_end_row},'Campaign Data'!$A$2:$A${camp_end_row},$A{r})",
                f"=SUMIFS('Campaign Data'!$K$2:$K${camp_end_row},'Campaign Data'!$A$2:$A${camp_end_row},$A{r})",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\")",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Junk\")",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Duplicate\")",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Hot\")",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Warm\")",
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r},'CRM Leads'!$L$2:$L${crm_end_row},\"Valid\",'CRM Leads'!$M$2:$M${crm_end_row},\"Cold\")",
                f'=IFERROR(B{r}/D{r},"N/A")',
                f'=IF(D{r}>={DAILY_VALID_LEAD_TARGET},"Achieved","Missed")',
                f"=COUNTIFS('CRM Leads'!$B$2:$B${crm_end_row},$A{r})-C{r}",
            ]
        )

    last_d_row = 1 + len(daily_dates)
    tot_r = last_d_row + 1
    rows.append(
        [
            "Total / Average",
            f"=SUM(B2:B{last_d_row})",
            f"=SUM(C2:C{last_d_row})",
            f"=SUM(D2:D{last_d_row})",
            f"=SUM(E2:E{last_d_row})",
            f"=SUM(F2:F{last_d_row})",
            f"=SUM(G2:G{last_d_row})",
            f"=SUM(H2:H{last_d_row})",
            f"=SUM(I2:I{last_d_row})",
            f'=IFERROR(B{tot_r}/D{tot_r},"N/A")',
            f'=CONCATENATE(COUNTIF(K2:K{last_d_row},"Achieved"),"/",COUNTA(K2:K{last_d_row})," days")',
            f"=SUM(L2:L{last_d_row})",
        ]
    )
    return rows


def build_evaluation_rows(eval_report: EvaluationReport, summary: CampaignAnalysisSummary) -> list[list[Any]]:
    """Build structured rows for the Evaluation tab."""
    rows: list[list[Any]] = [
        ["Evaluation Category", "Metric", "Value", "Notes / Methodology"],
        ["Deterministic Validation", "Total CRM Records Processed", eval_report.total_leads_processed, "Verified full CRM row coverage"],
        ["Deterministic Validation", "Deterministic Rule Invariants Passed", str(eval_report.deterministic_invariants_passed), "All rows have valid Label & Reason; only Valid rows have Interest"],
        ["Deterministic Validation", "Valid / Junk / Duplicate Split", f"{eval_report.valid_count} Valid / {eval_report.junk_count} Junk / {eval_report.duplicate_count} Duplicate", "Applied strictly in Junk -> Duplicate -> Valid order"],
        ["LLM Quality", "Ambiguous Messages Routed to LLM", eval_report.llm_messages_classified, "Contextual/Hinglish messages evaluated via structured JSON schema"],
        ["LLM Quality", "LLM Schema / Parsing Failures", eval_report.llm_schema_failures, "Tracked before fallback/repair"],
        ["Human-Reviewed Accuracy", "Verified Human-Labelled Records", eval_report.human_reviewed_count, "Loaded from evaluation/manual_feedback.csv (never fabricated 100%)"],
        ["Human-Reviewed Accuracy", "Lead Classification Accuracy", eval_report.lead_classification_accuracy, "Requires verified human labels in manual_feedback.csv"],
        ["Human-Reviewed Accuracy", "Junk Identification Accuracy", eval_report.junk_identification_accuracy, "Measured against human-verified Junk labels"],
        ["Human-Reviewed Accuracy", "Duplicate Identification Accuracy", eval_report.duplicate_identification_accuracy, "Measured against human-verified Duplicate labels"],
        ["Human-Reviewed Accuracy", "Interest Classification Accuracy", eval_report.interest_classification_accuracy, "Measured on Valid leads with verified Interest labels"],
        ["Human-Reviewed Accuracy", "False Positives (Predicted Valid, Actually Junk/Dup)", eval_report.false_positives, "Only counted on human-reviewed entries"],
        ["Human-Reviewed Accuracy", "False Negatives (Predicted Junk/Dup, Actually Valid)", eval_report.false_negatives, "Only counted on human-reviewed entries"],
        ["Human-Reviewed Accuracy", "Manual Corrections Logged", eval_report.manual_corrections_count, "Stored in evaluation/manual_feedback.csv for future evaluation runs"],
        ["Guardrails & Providers", "Recommendation Validation Failures", eval_report.recommendation_validation_failures, "Agency rule or schema check failures"],
        ["Guardrails & Providers", "Provider / Model Execution Calls", eval_report.provider_calls_total, "Total inference calls across run"],
        ["Guardrails & Providers", "Provider / Model Execution Failures", eval_report.provider_execution_failures, "Logged failures triggering retries or fallback"],
        ["Guardrails & Providers", "Average Provider Latency (ms)", eval_report.avg_provider_latency_ms, "Measured per API request"],
        ["Prompt Governance", "Prompt Versions Used", str(eval_report.prompt_versions_used), "Auditable prompt versions stored in prompts/*.txt"],
        ["AI Narrative Telemetry", "Campaign Analysis AI Provider", f"{summary.ai_provider}:{summary.ai_model}", summary.ai_narrative.executive_summary],
    ]
    return rows


def build_client_update_rows(
    client_update: ClientUpdateResult,
    summary: CampaignAnalysisSummary,
    run_timestamp: str,
) -> list[list[Any]]:
    """Build structured rows for the Client Update tab."""
    return [
        ["Field", "Value"],
        ["Run Timestamp", run_timestamp],
        ["Line Count (Max 6)", client_update.line_count],
        ["Character Count", client_update.char_count],
        ["AI Provider / Model", f"{client_update.provider} ({client_update.model})"],
        ["Prompt Version", client_update.prompt_version],
        ["WhatsApp Client Update (Ready to Copy)", client_update.message],
        ["AI Executive Summary", summary.ai_narrative.executive_summary],
        ["AI Key Observations", "\n".join(f"- {o}" for o in summary.ai_narrative.key_observations)],
        ["AI Reconciliation Notes", summary.ai_narrative.reconciliation_notes],
    ]


def build_excel_report(
    output_path: Path,
    campaign_df: pd.DataFrame,
    classified_crm_df: pd.DataFrame,
    summary: CampaignAnalysisSummary,
    suggestions_df: pd.DataFrame,
    alerts_df: pd.DataFrame,
    change_log_df: pd.DataFrame,
    client_update: ClientUpdateResult,
    eval_report: EvaluationReport,
    run_timestamp: str,
) -> Path:
    """Create a styled local Excel workbook mirroring all Google Sheets tabs, formulas, conditional formatting, and chart."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    header_fill = PatternFill("solid", fgColor="1B365D")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    total_fill = PatternFill("solid", fgColor="E8EEF5")
    total_font = Font(bold=True, size=10)
    thin_border = Border(
        left=Side(style="thin", color="D0D7DE"),
        right=Side(style="thin", color="D0D7DE"),
        top=Side(style="thin", color="D0D7DE"),
        bottom=Side(style="thin", color="D0D7DE"),
    )

    def _style_sheet(ws: openpyxl.worksheet.worksheet.Worksheet, header_row: int = 1) -> None:
        ws.freeze_panes = f"A{header_row + 1}"
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=header_row, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

            max_len = len(str(cell.value or ""))
            for r_idx in range(header_row + 1, ws.max_row + 1):
                c = ws.cell(row=r_idx, column=col_idx)
                c.border = thin_border
                c.alignment = Alignment(vertical="top", wrap_text=True)
                val_str = str(c.value or "")
                if not val_str.startswith("="):
                    max_len = max(max_len, min(len(val_str), 48))
            ws.column_dimensions[get_column_letter(col_idx)].width = max(13, min(max_len + 4, 46))

    # 1. Campaign Data
    ws_camp = wb.create_sheet("Campaign Data")
    camp_cols = list(campaign_df.columns)
    ws_camp.append(camp_cols)
    for _, row in campaign_df.iterrows():
        vals = []
        for col in camp_cols:
            v = row[col]
            if col == "Date":
                vals.append(_parse_iso_date(v))
            elif pd.isna(v):
                vals.append(None)
            else:
                vals.append(v)
        ws_camp.append(vals)
    for r in range(2, ws_camp.max_row + 1):
        ws_camp.cell(row=r, column=1).number_format = "yyyy-mm-dd"
    _style_sheet(ws_camp)

    # 2. CRM Leads
    ws_crm = wb.create_sheet("CRM Leads")
    crm_cols = list(classified_crm_df.columns)
    ws_crm.append(crm_cols)
    for _, row in classified_crm_df.iterrows():
        vals = []
        for col in crm_cols:
            v = row[col]
            if col == "Date":
                vals.append(_parse_iso_date(v))
            elif pd.isna(v):
                vals.append("")
            else:
                vals.append(v)
        ws_crm.append(vals)
    for r in range(2, ws_crm.max_row + 1):
        ws_crm.cell(row=r, column=2).number_format = "yyyy-mm-dd"
    _style_sheet(ws_crm)

    camp_end_row = 1 + len(campaign_df)
    crm_end_row = 1 + len(classified_crm_df)
    daily_dates = [_parse_iso_date(d["Date"]) for d in summary.daily_rows]
    daily_end_row = 1 + len(daily_dates)

    # 3. Summary
    ws_sum = wb.create_sheet("Summary")
    sum_rows = build_summary_rows_with_formulas(
        summary.campaign_rows, camp_end_row, crm_end_row, daily_end_row
    )
    for r_vals in sum_rows:
        ws_sum.append(r_vals)
    _style_sheet(ws_sum)
    tot_r = 2 + len(summary.campaign_rows)
    for col_idx in range(1, len(SUMMARY_HEADERS) + 1):
        ws_sum.cell(row=tot_r, column=col_idx).fill = total_fill
        ws_sum.cell(row=tot_r, column=col_idx).font = total_font
    for r in range(2, tot_r + 1):
        for c_idx in (4, 5, 9, 10, 19, 20):
            ws_sum.cell(row=r, column=c_idx).number_format = "#,##0.00"
        for c_idx in (8, 21, 22):
            ws_sum.cell(row=r, column=c_idx).number_format = "0.00"

    # Conditional formatting on Summary
    red_fill = PatternFill(start_color="F8D7DA", end_color="F8D7DA", fill_type="solid")
    amber_fill = PatternFill(start_color="FFF3CD", end_color="FFF3CD", fill_type="solid")
    ws_sum.conditional_formatting.add(
        f"T2:T{tot_r}", CellIsRule(operator="greaterThan", formula=["1200"], stopIfTrue=True, fill=red_fill)
    )
    ws_sum.conditional_formatting.add(
        f"T2:T{tot_r}", CellIsRule(operator="greaterThan", formula=["800"], stopIfTrue=True, fill=amber_fill)
    )
    ws_sum.conditional_formatting.add(
        f"U2:U{tot_r}", CellIsRule(operator="greaterThan", formula=["120"], stopIfTrue=True, fill=red_fill)
    )
    ws_sum.conditional_formatting.add(
        f"V{tot_r}:V{tot_r}", CellIsRule(operator="lessThan", formula=["25"], stopIfTrue=True, fill=red_fill)
    )

    # 4. Daily Trend + Dual-Axis Chart
    ws_daily = wb.create_sheet("Daily Trend")
    daily_rows = build_daily_trend_rows_with_formulas(daily_dates, camp_end_row, crm_end_row)
    for r_vals in daily_rows:
        ws_daily.append(r_vals)
    _style_sheet(ws_daily)
    for r in range(2, daily_end_row + 1):
        ws_daily.cell(row=r, column=1).number_format = "yyyy-mm-dd"
        ws_daily.cell(row=r, column=2).number_format = "#,##0"
        ws_daily.cell(row=r, column=10).number_format = "#,##0.00"
    for col_idx in range(1, len(DAILY_TREND_HEADERS) + 1):
        ws_daily.cell(row=daily_end_row + 1, column=col_idx).fill = total_fill
        ws_daily.cell(row=daily_end_row + 1, column=col_idx).font = total_font

    ws_daily.conditional_formatting.add(
        f"J2:J{daily_end_row}", CellIsRule(operator="greaterThan", formula=["1200"], stopIfTrue=True, fill=red_fill)
    )
    ws_daily.conditional_formatting.add(
        f"J2:J{daily_end_row}", CellIsRule(operator="greaterThan", formula=["800"], stopIfTrue=True, fill=amber_fill)
    )
    ws_daily.conditional_formatting.add(
        f"D2:D{daily_end_row}", CellIsRule(operator="lessThan", formula=["25"], stopIfTrue=True, fill=amber_fill)
    )

    # Dual-axis combo chart: Daily Spend (bar) + Valid CRM Leads (secondary line)
    bar = BarChart()
    bar.title = "Daily Ad Spend (₹) vs. Valid CRM Leads (16–29 Nov 2026)"
    bar.y_axis.title = "Daily Spend (₹)"
    bar.x_axis.title = "Date"
    bar.height = 12
    bar.width = 24
    spend_ref = Reference(ws_daily, min_col=2, min_row=1, max_row=daily_end_row)
    cats_ref = Reference(ws_daily, min_col=1, min_row=2, max_row=daily_end_row)
    bar.add_data(spend_ref, titles_from_data=True)
    bar.set_categories(cats_ref)

    line = LineChart()
    leads_ref = Reference(ws_daily, min_col=4, min_row=1, max_row=daily_end_row)
    line.add_data(leads_ref, titles_from_data=True)
    line.y_axis.axId = 200
    line.y_axis.title = "Valid CRM Leads"
    line.y_axis.crosses = "max"
    bar += line
    ws_daily.add_chart(bar, "A19")

    # 5-9. Agent output tabs
    def _df_to_sheet(title: str, df_in: pd.DataFrame) -> None:
        ws = wb.create_sheet(title)
        ws.append(list(df_in.columns))
        for _, row in df_in.iterrows():
            ws.append([("" if pd.isna(row[c]) else row[c]) for c in df_in.columns])
        _style_sheet(ws)

    _df_to_sheet("Bid Suggestions", suggestions_df)
    _df_to_sheet("Alerts", alerts_df)
    _df_to_sheet("Change Log", change_log_df)

    ws_upd = wb.create_sheet("Client Update")
    for r_vals in build_client_update_rows(client_update, summary, run_timestamp):
        ws_upd.append(r_vals)
    _style_sheet(ws_upd)

    ws_eval = wb.create_sheet("Evaluation")
    for r_vals in build_evaluation_rows(eval_report, summary):
        ws_eval.append(r_vals)
    _style_sheet(ws_eval)

    wb.save(output_path)
    return output_path
