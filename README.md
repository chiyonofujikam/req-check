# Reqcheck

A minimal requirements review app built with **React JavaScript** and **FastAPI**. Import an Excel workbook, select the requirements sheet, and use **TypeSafe Jev** to check every requirement against the weighted rules in `misc/rules.xlsx`.

The interface includes automatic sheet/column detection, an import preview, live review progress, search and score filters, per-rule details, cancellation, and automatic Excel reports. No database is needed.

## Run on Windows

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js **22.12+** (Node 24 also works). uv manages the backend's Python environment and dependencies; Python 3.12 is selected in `backend/.python-version`.

```powershell
# From this repository:
uv sync --project backend --locked
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run build
if (-not (Test-Path .env)) { Copy-Item .env-example .env }
```

Set `TYPESAFE_API_KEY` in `.env` to your actual TypeSafe key. Keep this file private. Optionally set `TYPESAFE_DEFAULT_MODEL`; it defaults to `jev-latest`. Restart the backend after changing environment settings.

```powershell
.\start.ps1
```

Open **http://127.0.0.1:8000**. The script serves the built React app and the API from one FastAPI process. If PowerShell blocks scripts, run the equivalent command directly:

```powershell
uv run --project backend --locked --no-dev --no-active uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

`start.ps1` also supports the project-local uv installation at `.runtime/uv/uv.exe`, if present. It syncs the locked runtime dependencies into `backend/.venv` before starting. If the frontend is already built, you can run the script directly. Import and preview work without an API key; scoring requires a valid key and an account with access to Jev.

You do not need to activate a virtual environment. Startup always uses `backend/.venv`, even when a different environment is active. The server runs in your current terminal and stays there until you press **Ctrl+C**. If the port is occupied, stop the existing server in its original terminal, or choose another port with `.\start.ps1 -Port 8001`.

## Use the app

1. Choose an `.xlsx` workbook, drop it onto the upload area, or open the provided workbook from `inputs/`.
2. Confirm the worksheet, requirement text column, and optional ID column. The supplied file automatically selects its requirements sheet and `Content` / `Requirement ID` columns. Under **More options**, an optional Type column restricts review to rows labelled `Requirement`, `Requirements`, or `Req`.
3. Click **Review requirements**. Scores appear as each requirement completes. Open any requirement to see every rule score, with the lowest first.
4. When the review finishes, an Excel report is automatically saved in `outputs/reviews/`. Click **Download Excel** to keep a copy. The report contains a **Results** sheet with overall and per-rule scores, and a **Rules** sheet with the descriptions and weights used for that review. Failed rows keep their error information and blank scores. A stopped review also saves its available results.

Saved reports remain on disk after the server restarts or the in-memory review expires. The original uploaded Excel file is not changed. The CSV API endpoint remains available for integrations.

Only the first five data rows appear in the import preview. The backend reviews **all matching nonblank rows**, up to 500 requirements per review. Source row numbers keep repeated requirement IDs distinguishable.

## Scoring

`misc/rules.xlsx` is the authoritative rule source. It must have `Rule ID`, `Description`, and `Weight` columns, unique IDs, and nonnegative weights with a positive total. All rules are scored, including zero-weight rules; a weight of zero means the rule does not contribute to the overall score. The supplied rules workbook contains 48 checks. Embedded rule sheets in uploaded files do not replace these rules. Edit the rule workbook to change the checklist; new reviews load the current rules and retain their own snapshot for export.

Each requirement is sent to Jev with one `Score` question per rule. Ten ordered quality criteria produce native scores from 0 to 9; adding one presents scores from **1 to 10**. Scores may be fractional because Jev uses the answer probabilities.

```text
Overall quality = sum(rule score × rule weight) / sum(rule weights)
```

The workspace average is the unweighted mean of successfully reviewed requirements. Overall scores below 7 are marked **Needs attention**. Conditional rules that do not apply to the statement receive the highest score. Rules needing outside context are assessed only against what the statement makes explicit.

Jev returns typed scores, not written explanations or rewrites. The interface highlights low-scoring rules and their descriptions. Scores support review of wording; they do not establish engineering correctness or document-level consistency. Provider errors stay visible and never receive substitute scores.

Uses the [official TypeSafe Python SDK](https://github.com/typesafe-ai/typesafe-sdk-python) and [Score primitive](https://docs.typesafe.ai/primitives/score). API credentials remain on the backend. Requirement text and rule descriptions are transmitted to the configured TypeSafe API when a review starts.

## Development

Run two terminals from the repository root:

```powershell
# Terminal 1: FastAPI, with API docs at /docs
uv run --project backend --locked --no-active uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2: React, with hot reload and /api proxy
npm.cmd --prefix frontend run dev
```

Open http://127.0.0.1:5173. Rebuild the frontend after changes when using the single-server `start.ps1` mode.

```powershell
uv run --project backend --locked --no-active python -m pytest backend\tests -q
npm.cmd --prefix frontend run build
```

Backend dependencies are declared in `backend/pyproject.toml` and pinned in the committed `backend/uv.lock`. Test dependencies live in the `dev` group, which uv includes by default; the production startup command excludes that group. Run these commands from the repository root:

```powershell
uv add --project backend <package>
uv add --project backend --dev <test-package>
uv remove --project backend <package>
uv lock --project backend --upgrade
uv sync --project backend --locked
```

Commit both `pyproject.toml` and `uv.lock` after dependency changes. Use `--locked` for setup, startup, and tests so a stale lockfile is reported instead of silently changed. The former root `.venv` is no longer used by these commands.

## Local storage and limits

Uploaded workbooks and live review state remain in process memory, expire after two hours of inactivity, and are lost on restart. Saved Excel reports in `outputs/reviews/` are retained until you remove them. Capacity is ten workbooks and ten live reviews; the oldest inactive entries are removed as needed. Run **one Uvicorn worker** so uploads and background jobs share the same memory.

Imports accept `.xlsx` files up to 10 MB, 20 sheets, 80 columns and 5,000 data rows per sheet, with at most 250,000 cells in total. A review accepts up to 500 nonblank requirements. Three reviews and three Jev calls may run concurrently. Transient provider failures are retried with backoff; individual failed requirements remain visible while other results complete.

This application is intended for local use on `127.0.0.1`. It has no account system or durable job queue. The original Excel files are read without modification.
