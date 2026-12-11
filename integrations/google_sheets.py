"""Google Sheets API integration (gspread + Google Sheets v4 batchUpdate for formatting & chart)."""
from __future__ import annotations

import logging
from typing import Any
import pandas as pd
import gspread
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google.oauth2.service_account import Credentials as ServiceAccountCredentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from agent.campaign_analyser import CampaignAnalysisSummary
from agent.client_report import ClientUpdateResult
from config.settings import Settings
from evaluation.metrics import EvaluationReport
from integrations.workbook_builder import (
    DAILY_TREND_HEADERS,
    SUMMARY_HEADERS,
    build_client_update_rows,
    build_daily_trend_rows_with_formulas,
    build_evaluation_rows,
    build_summary_rows_with_formulas,
)

logger = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
]

TAB_ORDER = [
    "Campaign Data",
    "CRM Leads",
    "Summary",
    "Daily Trend",
    "Bid Suggestions",
    "Alerts",
    "Change Log",
    "Client Update",
    "Evaluation",
]


class GoogleSheetsReporter:
    """Reads/writes all 9 reporting & agent tabs in Google Sheets with formulas, formatting, and charts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._creds = None
        self._gc: gspread.Client | None = None
        self._sheets_service = None
        self._spreadsheet: gspread.Spreadsheet | None = None

    def is_configured(self) -> bool:
        if self.settings.google_auth_mode == "service_account":
            return self.settings.google_service_account_file.exists()
        if self.settings.google_auth_mode == "oauth":
            return (
                self.settings.google_oauth_client_file.exists()
                or self.settings.google_oauth_token_file.exists()
            )
        return False

    def connect(self) -> str:
        """Authenticate and open or create the target Google Spreadsheet. Returns spreadsheet URL."""
        if self.settings.google_auth_mode == "service_account":
            sa_path = self.settings.google_service_account_file
            if not sa_path.exists():
                raise FileNotFoundError(f"Google service account JSON not found: {sa_path}")
            self._creds = ServiceAccountCredentials.from_service_account_file(
                str(sa_path), scopes=SCOPES
            )
        elif self.settings.google_auth_mode == "oauth":
            creds = None
            tok_path = self.settings.google_oauth_token_file
            if tok_path.exists():
                creds = Credentials.from_authorized_user_file(str(tok_path), SCOPES)
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                else:
                    cli_path = self.settings.google_oauth_client_file
                    if not cli_path.exists():
                        raise FileNotFoundError(f"OAuth client JSON not found: {cli_path}")
                    flow = InstalledAppFlow.from_client_secrets_file(str(cli_path), SCOPES)
                    creds = flow.run_local_server(port=0)
                tok_path.parent.mkdir(parents=True, exist_ok=True)
                tok_path.write_text(creds.to_json(), encoding="utf-8")
            self._creds = creds
        else:
            raise ValueError(f"Unsupported GOOGLE_AUTH_MODE: {self.settings.google_auth_mode}")

        self._gc = gspread.authorize(self._creds)
        self._sheets_service = build("sheets", "v4", credentials=self._creds, cache_discovery=False)

        if self.settings.google_spreadsheet_id:
            self._spreadsheet = self._gc.open_by_key(self.settings.google_spreadsheet_id)
        else:
            self._spreadsheet = self._gc.create(self.settings.google_spreadsheet_title)
            logger.info("Created new Google Spreadsheet: %s", self._spreadsheet.url)

        return self._spreadsheet.url

    def read_tab_dataframe(self, tab_name: str) -> pd.DataFrame | None:
        """Read an existing tab into a DataFrame if present and non-empty."""
        if self._spreadsheet is None:
            return None
        try:
            ws = self._spreadsheet.worksheet(tab_name)
        except gspread.WorksheetNotFound:
            return None
        records = ws.get_all_records()
        if not records:
            return pd.DataFrame()
        return pd.DataFrame(records)

    def _get_or_create_tab(self, title: str, rows: int = 100, cols: int = 26) -> gspread.Worksheet:
        assert self._spreadsheet is not None
        try:
            ws = self._spreadsheet.worksheet(title)
            ws.clear()
            return ws
        except gspread.WorksheetNotFound:
            return self._spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)

    @staticmethod
    def _df_to_matrix(df: pd.DataFrame) -> list[list[Any]]:
        cols = list(df.columns)
        matrix: list[list[Any]] = [cols]
        for _, row in df.iterrows():
            vals = []
            for c in cols:
                v = row[c]
                if pd.isna(v):
                    vals.append("")
                elif isinstance(v, (bool,)):
                    vals.append(str(v))
                else:
                    vals.append(v.item() if hasattr(v, "item") else v)
            matrix.append(vals)
        return matrix

    def write_all_tabs(
        self,
        campaign_df: pd.DataFrame,
        classified_crm_df: pd.DataFrame,
        summary: CampaignAnalysisSummary,
        suggestions_df: pd.DataFrame,
        alerts_df: pd.DataFrame,
        change_log_df: pd.DataFrame,
        client_update: ClientUpdateResult,
        eval_report: EvaluationReport,
        run_timestamp: str,
    ) -> str:
        """Populate all 9 tabs, live formulas, conditional formatting, and Daily Trend chart."""
        assert self._spreadsheet is not None and self._sheets_service is not None

        camp_end_row = 1 + len(campaign_df)
        crm_end_row = 1 + len(classified_crm_df)
        daily_dates = [d["Date"] for d in summary.daily_rows]
        daily_end_row = 1 + len(daily_dates)

        tab_payloads: dict[str, list[list[Any]]] = {
            "Campaign Data": self._df_to_matrix(campaign_df),
            "CRM Leads": self._df_to_matrix(classified_crm_df),
            "Summary": build_summary_rows_with_formulas(
                summary.campaign_rows, camp_end_row, crm_end_row, daily_end_row
            ),
            "Daily Trend": build_daily_trend_rows_with_formulas(
                daily_dates, camp_end_row, crm_end_row
            ),
            "Bid Suggestions": self._df_to_matrix(suggestions_df),
            "Alerts": self._df_to_matrix(alerts_df),
            "Change Log": self._df_to_matrix(change_log_df),
            "Client Update": build_client_update_rows(client_update, summary, run_timestamp),
            "Evaluation": build_evaluation_rows(eval_report, summary),
        }

        ws_ids: dict[str, int] = {}
        for title in TAB_ORDER:
            matrix = tab_payloads[title]
            ws = self._get_or_create_tab(
                title, rows=max(50, len(matrix) + 20), cols=max(15, max(len(r) for r in matrix) + 2)
            )
            ws.update(values=matrix, range_name="A1", value_input_option="USER_ENTERED")
            ws_ids[title] = ws.id

        # Remove default Sheet1 if still present and not in TAB_ORDER
        for ws in list(self._spreadsheet.worksheets()):
            if ws.title == "Sheet1" and "Sheet1" not in TAB_ORDER:
                try:
                    self._spreadsheet.del_worksheet(ws)
                except Exception:
                    pass

        self._apply_formatting_and_chart(
            ws_ids=ws_ids,
            num_campaigns=len(summary.campaign_rows),
            daily_end_row=daily_end_row,
        )
        return self._spreadsheet.url

    def _apply_formatting_and_chart(
        self,
        ws_ids: dict[str, int],
        num_campaigns: int,
        daily_end_row: int,
    ) -> None:
        assert self._spreadsheet is not None and self._sheets_service is not None
        requests_body: list[dict[str, Any]] = []

        # Header styling & frozen row 1 across all tabs
        for title, sid in ws_ids.items():
            requests_body.append(
                {
                    "updateSheetProperties": {
                        "properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
                        "fields": "gridProperties.frozenRowCount",
                    }
                }
            )
            requests_body.append(
                {
                    "repeatCell": {
                        "range": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": {"red": 0.106, "green": 0.212, "blue": 0.365},
                                "textFormat": {"foregroundColor": {"red": 1, "green": 1, "blue": 1}, "bold": True},
                                "horizontalAlignment": "CENTER",
                            }
                        },
                        "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
                    }
                }
            )

        # Summary conditional formatting: Cost/Valid Lead (col T = index 19), Budget Util (col U = 20), Volume (col V = 21)
        sum_id = ws_ids["Summary"]
        tot_row_idx = 1 + num_campaigns  # 0-based index of Total row
        requests_body.extend(
            [
                # CPVal > 1200 (red)
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [{"sheetId": sum_id, "startRowIndex": 1, "endRowIndex": tot_row_idx + 1, "startColumnIndex": 19, "endColumnIndex": 20}],
                            "booleanRule": {
                                "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "1200"}]},
                                "format": {"backgroundColor": {"red": 0.97, "green": 0.84, "blue": 0.85}},
                            },
                        },
                        "index": 0,
                    }
                },
                # CPVal > 800 (amber)
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [{"sheetId": sum_id, "startRowIndex": 1, "endRowIndex": tot_row_idx + 1, "startColumnIndex": 19, "endColumnIndex": 20}],
                            "booleanRule": {
                                "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "800"}]},
                                "format": {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.80}},
                            },
                        },
                        "index": 1,
                    }
                },
                # Budget utilisation > 120% (red)
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [{"sheetId": sum_id, "startRowIndex": 1, "endRowIndex": tot_row_idx + 1, "startColumnIndex": 20, "endColumnIndex": 21}],
                            "booleanRule": {
                                "condition": {"type": "NUMBER_GREATER", "values": [{"userEnteredValue": "120"}]},
                                "format": {"backgroundColor": {"red": 0.97, "green": 0.84, "blue": 0.85}},
                            },
                        },
                        "index": 2,
                    }
                },
                # Overall Daily Valid Lead Avg < 25 (red)
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [{"sheetId": sum_id, "startRowIndex": tot_row_idx, "endRowIndex": tot_row_idx + 1, "startColumnIndex": 21, "endColumnIndex": 22}],
                            "booleanRule": {
                                "condition": {"type": "NUMBER_LESS", "values": [{"userEnteredValue": "25"}]},
                                "format": {"backgroundColor": {"red": 0.97, "green": 0.84, "blue": 0.85}},
                            },
                        },
                        "index": 3,
                    }
                },
            ]
        )

        # Daily Trend conditional formatting & Dual-Axis Combo Chart
        daily_id = ws_ids["Daily Trend"]
        requests_body.extend(
            [
                {
                    "addConditionalFormatRule": {
                        "rule": {
                            "ranges": [{"sheetId": daily_id, "startRowIndex": 1, "endRowIndex": daily_end_row, "startColumnIndex": 3, "endColumnIndex": 4}],
                            "booleanRule": {
                                "condition": {"type": "NUMBER_LESS", "values": [{"userEnteredValue": "25"}]},
                                "format": {"backgroundColor": {"red": 1.0, "green": 0.95, "blue": 0.80}},
                            },
                        },
                        "index": 0,
                    }
                },
                {
                    "addChart": {
                        "chart": {
                            "spec": {
                                "title": "Daily Ad Spend (₹) vs. Valid CRM Leads (16–29 Nov 2026)",
                                "basicChart": {
                                    "chartType": "COMBO",
                                    "legendPosition": "TOP_LEGEND",
                                    "axis": [
                                        {"position": "BOTTOM_AXIS", "title": "Date"},
                                        {"position": "LEFT_AXIS", "title": "Daily Spend (₹)"},
                                        {"position": "RIGHT_AXIS", "title": "Valid CRM Leads"},
                                    ],
                                    "domains": [
                                        {
                                            "domain": {
                                                "sourceRange": {
                                                    "sources": [
                                                        {
                                                            "sheetId": daily_id,
                                                            "startRowIndex": 0,
                                                            "endRowIndex": daily_end_row,
                                                            "startColumnIndex": 0,
                                                            "endColumnIndex": 1,
                                                        }
                                                    ]
                                                }
                                            }
                                        }
                                    ],
                                    "series": [
                                        {
                                            "series": {
                                                "sourceRange": {
                                                    "sources": [
                                                        {
                                                            "sheetId": daily_id,
                                                            "startRowIndex": 0,
                                                            "endRowIndex": daily_end_row,
                                                            "startColumnIndex": 1,
                                                            "endColumnIndex": 2,
                                                        }
                                                    ]
                                                }
                                            },
                                            "type": "COLUMN",
                                            "targetAxis": "LEFT_AXIS",
                                        },
                                        {
                                            "series": {
                                                "sourceRange": {
                                                    "sources": [
                                                        {
                                                            "sheetId": daily_id,
                                                            "startRowIndex": 0,
                                                            "endRowIndex": daily_end_row,
                                                            "startColumnIndex": 3,
                                                            "endColumnIndex": 4,
                                                        }
                                                    ]
                                                }
                                            },
                                            "type": "LINE",
                                            "targetAxis": "RIGHT_AXIS",
                                        },
                                    ],
                                    "headerCount": 1,
                                },
                            },
                            "position": {
                                "overlayPosition": {
                                    "anchorCell": {"sheetId": daily_id, "rowIndex": 18, "columnIndex": 0},
                                    "widthPixels": 860,
                                    "heightPixels": 420,
                                }
                            },
                        }
                    }
                },
            ]
        )

        self._sheets_service.spreadsheets().batchUpdate(
            spreadsheetId=self._spreadsheet.id,
            body={"requests": requests_body},
        ).execute()
