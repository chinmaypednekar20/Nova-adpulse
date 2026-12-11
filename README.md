# Digital Udaan AI Automation — Nova Institute Campaign Analytics & Bidding Agent

A production-structured, deterministic + AI-powered campaign analytics, lead qualification, anomaly alerting, and bid-recommendation system built for the **Nova Institute of Management, Pune** dataset (`16–29 Nov 2026`).

---

## Key Capabilities

1. **Deterministic Lead Qualification & Hybrid Interest Scoring (`agent/lead_classifier.py`)**
   - Cleans Indian mobile numbers (removing only `+91`, spaces, hyphens; preserving malformed numbers for rejection).
   - Enforces strict priority order: **`Junk` → `Duplicate` → `Valid`** chronologically by `(Date, Time, Lead ID)` across all sources.
   - Assigns **`Hot` / `Warm` / `Cold`** interest levels **only to Valid leads**, using deterministic rules for explicit intent and structured-JSON LLM inference (`ModelRouter`) for contextual/Hinglish messages (e.g., `"Admission process kya hai?"`).
2. **Formula-Driven Reporting Workbook (`integrations/google_sheets.py` & `integrations/workbook_builder.py`)**
   - Generates 9 tabs: `Campaign Data`, `CRM Leads`, `Summary`, `Daily Trend` (with dual-axis Spend vs. Valid Leads combo chart), `Bid Suggestions`, `Alerts`, `Change Log`, `Client Update`, and `Evaluation`.
   - Uses live spreadsheet formulas (`SUMIFS`, `COUNTIFS`, `AVERAGEIFS`, `IFERROR`, `IF`, `CONCATENATE`) and conditional formatting rules (`Cost/Valid Lead > ₹800`, `> ₹1,200`, `Budget Utilisation > 120%`, `Daily Valid Leads < 25`).
3. **Configurable AI Provider Router (`providers/model_router.py`)**
   - Supports **local Ollama (`gpt-oss:20b`)** and **Groq Cloud API** configured via `.env`.
   - Pre-flight model availability check, exponential backoff retries, controlled JSON repair + Pydantic schema validation, automatic fallback to secondary provider, and secret-redacted telemetry logging.
   - Never rotates API keys to evade rate limits.
4. **Mandatory Agency Guardrails & Idempotency (`evaluation/validation.py`, `agent/alert_manager.py`, `agent/change_log.py`)**
   - Bid/target changes `<= 5%` → `Eligible for auto-approval`.
   - Bid/target changes `> 5%`, any budget change, or any campaign pause → `Awaiting human approval`.
   - Ad text/creatives are **never** edited by AI.
   - Daily alerts are deduplicated by `(Date | Campaign | Alert Type)`.
   - `Change Log` preserves existing human approval and application statuses across repeated runs.

---

## Project Structure

```text
├── run_agent.py                 # One-click Python CLI entrypoint
├── run_agent.bat                # Windows single-click launcher
├── requirements.txt
├── .env.example
├── config/settings.py           # Environment config & agency/business constants
├── providers/                   # Ollama, Groq, and ModelRouter (retry + fallback + JSON repair)
├── agent/                       # Data loader, lead classifier, analyser, alerts, bids, change log, WhatsApp report
├── integrations/                # Google Sheets API reporter + offline Excel workbook mirror
├── prompts/                     # Versioned system prompts (*.txt)
├── evaluation/                  # Pydantic schemas, agency rule guards, accuracy & feedback metrics
├── reports/                     # Execution logs, generated Excel report, 1-page review PDF
├── docs/                        # Demo guide & assignment reference docs
└── tests/                       # 44 pytest unit & integration tests
```

---

## Installation & Setup

### 1. Create Virtual Environment & Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure Environment (`.env`)
Copy `.env.example` to `.env`:
```powershell
Copy-Item .env.example .env
```
- **Local Ollama (Primary):** Ensure Ollama is running (`http://localhost:11434`) and `gpt-oss:20b` is pulled (`ollama pull gpt-oss:20b`).
- **Groq (Secondary/Fallback):** Add your single Groq API key to `GROQ_API_KEY` in `.env` (never commit `.env`).

### 3. Place Source Workbook
Ensure `Nova Institute Campaign Data.xlsx` is placed at `data/Nova Institute Campaign Data.xlsx` (gitignored to protect CRM personal information).

### 4. Google Sheets Setup (Optional Live Sync)
1. Enable **Google Sheets API** and **Google Drive API** in Google Cloud Console.
2. Create a **Service Account**, download its JSON key to `credentials/service_account.json` (gitignored).
3. Either:
   - Leave `GOOGLE_SPREADSHEET_ID=` blank in `.env` to auto-create a new spreadsheet, **or**
   - Create a Google Sheet, share it with your service account email as **Editor**, and paste its ID into `GOOGLE_SPREADSHEET_ID=` in `.env`.
   - Set sharing to **Anyone with the link can view** before assignment submission.

---

## Running the Agent

**Windows single-click:** double-click `run_agent.bat`

**CLI options:**
```powershell
# Full run (Ollama + Groq fallback + Google Sheets sync if configured + local Excel mirror)
.\.venv\Scripts\python.exe run_agent.py

# Local offline Excel report only (still runs AI models)
.\.venv\Scripts\python.exe run_agent.py --offline

# Fast deterministic dry-run without LLM calls
.\.venv\Scripts\python.exe run_agent.py --offline --no-ai
```

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## Troubleshooting

- **Ollama 500 / timeout on first request:** Large 20B models take ~20–60s to load into memory on cold start. Increase `OLLAMA_TIMEOUT_SECONDS=120` in `.env`; the router automatically retries with exponential backoff and falls back to Groq if configured.
- **Google Sheets `SpreadsheetNotFound`:** Confirm you shared the target Google Sheet with the `client_email` inside `credentials/service_account.json` with **Editor** access.
- **Groq 429 Rate Limit:** The router respects `Retry-After` and backs off exponentially or falls back to local Ollama. Never rotate keys to bypass quotas.
- **Public GitHub Privacy Check:** Before `git push`, run `git status` to verify `.env`, `credentials/*.json`, `data/*.xlsx`, `docs/*.xlsx`, and `reports/*.xlsx` are ignored and never committed.
