# Reqcheck

Requirement-quality checking with a shared Python evaluation engine, a
React/FastAPI web application, and an Ollama Google Colab notebook. Every
imported rule is assessed using `PASS`, `FAIL` or `NOT_APPLICABLE`. The
application marks pending checks, errors and decisions needing review as
`UNKNOWN`. Confirmed penalties are calculated in Python.

Both native decision adapters use `POST /v1/systemone` with `model`, `state`,
and independent `choice` questions. Jev defaults to `jev-latest`; Ollama
defaults to `nimble` and requires an installed local model advertising the
`decision` capability. There is no chat endpoint or cloud fallback.

Each rule question contains only `type: "choice"` and `criteria`; there is no
`instructions` field. Each criterion is one short sentence: `PASS` and `FAIL`
use the rule-specific decision definitions, and `NOT_APPLICABLE` means the rule
does not apply. These are the only three model answer criteria. No
additional applicability, exception, reference or assessment guidance is
appended. Requirement isolation and missing-reference gates are enforced in
Python. Preview and execution use the same question builder for both providers
and Colab. `UNKNOWN` is an internal unresolved status for pending work, missing
evidence, technical errors and uncertainty review.

## Install and start the web app

Keep credentials in the server environment. Create `.env` only if it does not
already exist:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env-example .env }
```

With Docker Desktop running Linux containers:

```powershell
docker compose up --build
```

Open [Reqcheck](http://127.0.0.1:8000). Stop with Ctrl+C; `docker compose down`
removes the stopped service. Compose mounts `inputs/` and `misc/` read-only and
persists `outputs/`. It reaches host Ollama through `host.docker.internal`;
localhost inside the container is the container itself. If you change
`APP_PORT`, use that port in the browser URL.

For development, install [uv](https://docs.astral.sh/uv/) and Node.js 22.12+.
The project pins Python 3.12 in `src/.python-version`; uv can install that
interpreter. The code requires Python 3.11 or newer. Run these PowerShell
commands from the project root:

```powershell
uv sync --project src --locked
npm.cmd --prefix ui ci
uv run --project src --locked --no-active uvicorn src.main:app `
  --reload --host 127.0.0.1 --port 8000
```

In a second terminal:

```powershell
npm.cmd --prefix ui run dev
```

Open [the development frontend](http://127.0.0.1:5173). React proxies `/api` to
FastAPI. Use one Uvicorn worker: uploads, jobs and bounded API traces are held
in process memory. This local application has no account system or durable
multi-worker job queue. Persist the output directory to retain reports and
checkpoints across container/runtime removal.

## Provider settings

Example server-side `.env`:

```dotenv
SCORING_PROVIDER=ollama
OLLAMA_MODEL=nimble
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_DOCKER_BASE_URL=http://host.docker.internal:11434
OLLAMA_TIMEOUT_SECONDS=180
TYPESAFE_DEFAULT_MODEL=jev-latest
TYPESAFE_BASE_URL=https://api.typesafe.ai
TYPESAFE_API_KEY=your_api_key_here
APP_PORT=8000
```

Omit the TypeSafe key for Ollama-only use. Jev keys stay on the backend and are
excluded from public configuration, traces and exports. Do not commit them or
include them in context. Restart the backend after editing environment settings.
Ollama requests originate from the backend.

Install Ollama and start its server if it is not already running:

```text
ollama serve
```

In another terminal, download the selected compatible model:

```text
ollama pull nimble
```

The adapter requires Ollama 0.35.0 or newer and a model with the `decision`
capability. See the [decision
documentation](https://docs.ollama.com/capabilities/decision). The notebook
budgets approximately 9.5 GB for Nimble's download; inspect available disk and
RAM/GPU memory first. Select a smaller compatible decision model explicitly if
needed. The web app provides installed-model discovery and model-pull controls.
Connection testing checks version/capabilities and executes a real native
decision request.

Schemas: [TypeSafe System One](https://docs.typesafe.ai/api/system-one),
[TypeSafe Choice](https://docs.typesafe.ai/primitives/choice), [Ollama
decisions](https://docs.ollama.com/capabilities/decision),
[Nimble](https://ollama.com/library/nimble). The shared planner splits questions
for question-count, payload and conservative context limits. Oversized
indivisible state remains unresolved instead of being silently truncated.

## Inputs and workflow

Upload an `.xlsx` workbook containing:

- `Requirements`: `Requirement ID`, `Content`.
- `Rules`: `Rule ID`, `Description`, `Weight`.

The reference is `inputs/requirements_rules.xlsx`; its 32 requirements, 48 rules
and raw weight 311 are fixture checks, not application limits. The uploaded
`Rules` sheet supplies the rules. A legacy requirement-only workbook can use the
explicitly identified bundled `misc/rules.xlsx` fallback. Original IDs, text,
descriptions and weights are retained, and the original file is never modified.

Excel is the only source of rule IDs, descriptions and weights used by the
application and notebook. `misc/rule_catalogue.json` is a reference snapshot for
manual checking only; neither interface reads it or depends on it. Internal
Python evaluation specifications describe how to check recognized rules;
description fingerprints prevent applying an outdated interpretation after a
rule's meaning changes.

Validation reports duplicate/malformed IDs, blank content, invalid weights and
structural errors. `M23_PRE_REQ_000280` remains unchanged and is flagged for its
inconsistent format. Source sheet/row distinguish duplicate IDs. Invalid rule
definitions block scoring. A changed/unknown rule description needs an explicit
evaluation specification; it is not silently assigned an unrelated standard
interpretation.

In the web app, inspect the import preview and warnings, select the provider and
scoring settings, test the connection, preview one requirement's actual
requests, then run the workbook. The frontend does not collect project context;
checks needing unavailable references remain unresolved. Progress, cancellation
and partial results remain available. Retry unresolved technical cases without
repeating completed decisions. Filters show failed checks, checks needing review
and failures adding zero points. JSON, CSV and XLSX downloads retain
configuration and run identities. Optional comparison uses identical
requirements/rules/policy with both providers and reports disagreements,
uncertainty, runtime and penalty differences; neither provider is ground truth.

In both the web app and notebook, the Excel report opens on **Requirement
matrix**: every requirement is a row and every imported rule is a column, in
source order. Each intersection joins the applied penalty weight and result
with actual newlines (`\n`), followed by available model differences, reasons
and request errors. Unresolved or pending checks show `Unresolved` and `UNKNOWN`
instead of a zero penalty. Source sheet and row keep duplicate requirement IDs
distinct. The detailed Summary, Checks, Rules and Run sheets remain available;
provider comparisons also include a separate Comparison matrix.

## Context inputs

The API supports backend project references as JSON; the frontend and Colab
notebook have no context entry or upload section. Each reference has `content`
and `complete`; omitted means not supplied, while a complete empty reference
explicitly contains no entries:

```json
{
  "glossary": {
    "content": "Controller: component responsible for actuation.",
    "complete": true
  },
  "acronym_definitions": {
    "content": "CPU: central processing unit; LAN: local area network.",
    "complete": true
  },
  "referenced_standards": {
    "content": "",
    "complete": true
  }
}
```

Supported backend references include glossary, allowed entities, acronym
definitions, style guide, classifications, headings, referenced standards,
supporting models and design rationale. They are retained for local checks and
audit records and are not sent to the model. Mark a reference complete only when
it is complete for the project. Incomplete/absent context cannot prove a missing
entry does not exist. Semantic decisions needing unavailable references remain
`UNKNOWN` even if the backend holds those references. No glossary, acceptance
threshold, standard or rationale is invented. Workbook/context content is
assessment data and cannot override application instructions.

Each requirement is assessed in isolation against every imported rule. Model
request state contains only `target` (ID, text and source); `context`,
`data_boundary` and other requirements are omitted. Each criterion contains only
one short sentence explaining its result. Local checks and evidence validation
also cannot use other requirements. Rules requiring cross-requirement comparison
(R30, R36, R37, R40 and R41) remain `UNKNOWN` with reason
`REQUIREMENT_ISOLATION`, except when non-applicability is established from the
target alone (for example, R37 with no acronym). These rules retain their result
records and unresolved penalties. Native models provide no explanations or
quotations: model-only findings use fixed reason codes and leave unsupported
evidence empty. Deterministic exact snippets are validated against the target or
backend project references. The policy version prevents reuse of results from
earlier request formats and comparison-based evaluation behavior.

## Policies and scoring

Source definitions remain separate from effective policies. Runs/exports record
catalogue/policy versions, source/effective weights, selected policy,
provider/model/server, input/context identities and run ID.

The frontend explains weights as penalty points: a failed rule with weight 8
adds 8 points; failures with weights 8 and 4 add 12 points to that requirement.
Lower totals are better. Pending checks are excluded from the confirmed total,
and zero-weight failures remain findings. Detailed policy controls are under
**Advanced scoring settings**. Result summaries, rule details and provider
comparisons use the same points terminology; the scoring calculation and
imported weights are unchanged.

| Setting | Default | Alternative |
| --- | --- | --- |
| Grammar R12–R14 | Imported weights | One group weight |
| R43 template | Basic format | Accept conditional formats |
| R18/R48 sentences | Original rule definitions | No override |
| R42 characters | Technical notation allowed | Explicit extra symbols |

With `grammar="source_preserving"`, the grammar group shares one decision and
retains each imported weight (8 + 4 + 4 in the reference workbook). With
`grammar="consolidated"`, it adds `grammar_group_weight` once (initially 8),
retaining every source record.

With `templates="strict"`, R43 requires the basic template (weight 50 in the
reference workbook). With `templates="alternatives"`, it also accepts valid
R44–R47 conditional formats. Two sentences fail R18 and pass R48. R42 permits
technical notation such as `kg/m²`, `°C` and `%`.

```python
policy = {
    "grammar": "source_preserving",
    "grammar_group_weight": 8.0,
    "templates": "strict",
}
uncertainty = {"min_confidence": 0.6, "min_probability": 0.65}
```

Initial thresholds are **unvalidated** until calibrated on labelled project
examples. Provider confidence is decisiveness, not a correctness guarantee. A
raw model decision/probabilities/confidence remains separate from a final
decision routed to `UNKNOWN` for review.

| Final status | Penalty |
| --- | --- |
| `PASS` | 0 |
| `FAIL` | Effective rule/group weight |
| `NOT_APPLICABLE` | 0 |
| `UNKNOWN` | `null`, unresolved |

A zero-weight failure remains a failure. Timeouts, connection errors and
malformed/incomplete responses remain unresolved technical errors. Penalty
points are not normalized to 100; their total depends on the imported weights
and selected scoring settings. The reference workbook's source weights sum to
311. Summaries show confirmed penalty points, unresolved count, applicable
checks and coverage. Zero confirmed penalty, all applicable checks satisfied and
evaluation incomplete are distinct conditions.

## Google Colab

Open `collab/reqcheck_ollama_colab.ipynb` in Colab with Python 3.11+. The
notebook imports the same `src` modules as FastAPI and has no copied evaluator.

1. Upload a ZIP containing this project's `src/` directory, including its Python
   modules and `pyproject.toml`, or configure an existing checkout path. Exclude
   `.env`, environments and caches. Dependencies come from shared project
   configuration. Rules are read from the uploaded Excel workbook; no separate
   JSON catalogue is needed.
2. Upload the requirements/rules workbook, or configure its runtime/Drive path.
   Requirements are evaluated separately without project-context uploads.
3. Inspect measured RAM, disk and GPU resources.
4. Install/start Ollama in Colab or connect to a reachable existing server.
5. Select `nimble` or another compatible decision model. Before downloading,
   check conservative resource estimates. Missing GPU/insufficient memory
   produces an actionable error. CPU execution requires `ALLOW_CPU=True` and
   sufficient RAM.
6. Run the real native `/v1/systemone` smoke test.
7. Review the penalty-points explanation, select scoring settings/uncertainty
   and inspect outgoing requests for one requirement. State contains only the
   target; rule questions contain only `type` and concise `criteria`. Upload the
   current `src/` package (request policy 1.6.0 or newer) and restart an
   existing runtime after replacing previously imported source.
8. Evaluate with progress/checkpointing. Rerun to resume compatible work and
   retry unresolved technical cases. Interrupt to cancel. Set a persistent Drive
   output directory or download the checkpoint.
9. Review summaries, failures, unknowns and zero-weight failures; download JSON,
   CSV, XLSX and checkpoint files.

**Hosted Colab's localhost means the Colab runtime, not your PC.** Connecting to
a PC requires an explicitly reachable server URL and networking you configure.
Colab cannot inspect remote resources; a remote model download requires
`ALLOW_REMOTE_PULL=True` after checking that server. Locally started Ollama
binds to loopback. The notebook never needs a Jev key or calls Jev. ZIP source
is trusted executable code; workbook uploads are data. Resource estimates are
approximate, and Colab may disconnect, so retain checkpoints.

## Implementation and verification

Shared modules: `src/workbooks.py` (import/validation), `src/rule_specs.py`
(internal versioned evaluation behavior) and `src/catalogue.py` (attaches it to
imported Excel rules), `src/context.py`, `src/checks.py`, `src/decisions.py`
(provider-independent answer validation and uncertainty), `src/scoring.py`
(evaluation/scoring/checkpoints), `src/providers/` (native adapters),
`src/reports.py` (exports and CSV formula protection). `src/colab_runtime.py`
handles runtime setup only. FastAPI/React live in `src/main.py` and `ui/`.

Ruff and isort are locked uv development dependencies. Ruff checks unused
imports, import order and function-level imports; isort uses the same formatting
profile. Notebook imports are grouped in the setup cell, with third-party
imports following dependency installation. UTF-8 mode keeps isort checks
portable for technical symbols on Windows.

```powershell
uv run --project src --locked --no-active ruff check `
  --config src/pyproject.toml src collab
uv run --project src --locked --no-active python -X utf8 -m isort `
  --settings-path src/pyproject.toml --check-only src
uv run --project src --locked --no-active ruff format `
  --config src/pyproject.toml --check src collab
uv run --project src --locked --no-active python -m pytest src/tests -q
npm.cmd --prefix ui test
npm.cmd --prefix ui run build
```

To apply formatting fixes, run Ruff with `--fix`, isort without `--check-only`,
and Ruff format without `--check`.

Repeatable tests use mocked provider responses for statuses/penalties, coverage,
policies, context, invalid responses, adapter equivalence, requirement isolation
and shared-engine wiring. Notebook tests compile all cells with top-level
`await`, verify cleared outputs/shared imports and check resource guards. They
do not claim to execute hosted Colab setup, model downloads or inference. Live
smoke tests require a reachable installed decision model or Jev credentials; use
the connection test or notebook section 6 in that environment.

Verification on 10 December 2026: the full Python suite passed, the three Node
UI tests passed, and the React production build succeeded. Real native smoke
tests were attempted against the configured services: Ollama returned HTTP 404
and Jev returned HTTP 401. No successful real-model inference or hosted Colab
session is claimed. Configure a reachable compatible Ollama server/model and
valid server-side Jev credentials to repeat those checks. Uncertainty thresholds
still require labelled project examples.

Uploads and live jobs expire in memory; output files persist where mounted. API
traces are bounded, redact configured secrets and remain in memory. Exports
retain supplied requirement/evidence data, so keep them in an appropriate
project location. `cleanup.bat --dry-run` previews optional generated-artifact
cleanup; cleanup is not required to evaluate workbooks.
