# Reqcheck

A minimal requirements review app built with **React JavaScript** and **FastAPI**. Import an Excel workbook, select the requirements sheet, and use **TypeSafe Jev** to check every requirement against the weighted rules in `misc/rules.xlsx`.

The interface includes automatic sheet/column detection, an import preview, live review progress, search and score filters, per-rule details, cancellation, and automatic Excel reports. No database is needed.

## Run with Docker Compose

Requires Docker Desktop running with Linux containers. Python, uv, Node.js, and the React build are managed inside the Docker image.

```powershell
# From this repository, create the configuration only if it does not exist:
if (-not (Test-Path .env)) { Copy-Item .env-example .env }
```

Set `TYPESAFE_API_KEY` in `.env` to your actual TypeSafe key. Keep this file private. Optionally set `TYPESAFE_DEFAULT_MODEL`; it defaults to `jev-latest`.

```powershell
docker compose up --build
```

Open **http://127.0.0.1:8000**. Compose stays attached to your terminal and shows the app logs. Press **Ctrl+C** to stop the app. To remove the stopped container and its network:

```powershell
docker compose down
```

Set `APP_PORT=8001` in `.env` if port 8000 is occupied, then open http://127.0.0.1:8001. Run `docker compose up --build` again after code or configuration changes.

The single `app` service runs FastAPI and serves the built React UI. The `misc/` and `inputs/` directories are mounted read-only; `outputs/` is writable, so saved Excel reports remain on your computer after containers stop or are removed. Credentials are supplied at runtime and excluded from the image build. Import and preview work without an API key; scoring requires a valid key and an account with access to Jev.

## Project layout

```text
src/             FastAPI application, uv project, lockfile, and tests
ui/              React JavaScript application and npm lockfile
misc/rules.xlsx  Review rules and weights
inputs/          Optional sample workbooks
outputs/reviews/ Automatically saved Excel reports
Dockerfile       React build and uv-managed Python runtime
compose.yaml     Local startup, configuration, ports, and persistent files
```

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

## Cleanup

Stop the app with **Ctrl+C**, then run the native Windows batch script:

```bat
cleanup.bat --dry-run
cleanup.bat
```

It removes local Python environments, `node_modules`, UI builds, Python bytecode, `.pytest_cache` at project/application/test roots and nested under `src/` or `ui/`, other tool caches, coverage files, logs, and `.runtime` (including the portable uv/Python tools). Source files, `.env`, dependency lockfiles, inputs, rules, and saved Excel reports are preserved. Docker Compose can rebuild without these host files.

```bat
cleanup.bat --reports
cleanup.bat --docker
cleanup.bat --docker --reports
```

`--reports` also deletes `outputs/`, including saved Excel reports. `--docker` removes this project's Compose containers, network, and local images; it does not prune global Docker caches or other projects. Options can be combined with `--dry-run`. Windows deletion errors remain visible; linked, inaccessible, or in-use paths are reported with a nonzero exit code. The script does not run PowerShell or require Python, uv, or Node.js.

## Development

Run two terminals from the repository root:

```powershell
# Terminal 1: FastAPI, with API docs at /docs
uv run --project src --locked --no-active uvicorn src.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2: React, with hot reload and /api proxy
npm.cmd --prefix ui run dev
```

For this optional host development workflow, install uv and Node.js 22.12+ first, then run `uv sync --project src --locked` and `npm.cmd --prefix ui ci`. Open http://127.0.0.1:5173. Stop the Compose service first if it occupies port 8000.

```powershell
uv run --project src --locked --no-active python -m pytest src\tests -q
npm.cmd --prefix ui run build
```

Backend dependencies are declared in `src/pyproject.toml` and pinned in the committed `src/uv.lock`. Test dependencies live in the `dev` group, which uv includes by default; the Docker image installs runtime dependencies only. Run these commands from the repository root:

```powershell
uv add --project src <package>
uv add --project src --dev <test-package>
uv remove --project src <package>
uv lock --project src --upgrade
uv sync --project src --locked
```

Commit both `src/pyproject.toml` and `src/uv.lock` after dependency changes, and commit `ui/package-lock.json` when UI dependencies change. Use `--locked` for setup and tests so a stale lockfile is reported instead of silently changed. Host Python environments and `node_modules` are excluded from Docker builds.

## Local storage and limits

Uploaded workbooks and live review state remain in process memory, expire after two hours of inactivity, and are lost on restart. Saved Excel reports in `outputs/reviews/` are retained until you remove them. Capacity is ten workbooks and ten live reviews; the oldest inactive entries are removed as needed. Run **one Uvicorn worker** so uploads and background jobs share the same memory.

Imports accept `.xlsx` files up to 10 MB, 20 sheets, 80 columns and 5,000 data rows per sheet, with at most 250,000 cells in total. A review accepts up to 500 nonblank requirements. Three reviews and three Jev calls may run concurrently. Transient provider failures are retried with backoff; individual failed requirements remain visible while other results complete.

This application is intended for local use on `127.0.0.1`. It has no account system or durable job queue. The original Excel files are read without modification.
