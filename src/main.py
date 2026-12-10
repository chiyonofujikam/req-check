"""Local, single-process review service. All uploaded data expires in memory."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import reports, scoring
from .api_calls import CallLog
from .ollama_models import OllamaModelManager, validate_model_name
from .providers import ProviderError, create_provider
from .settings import PROVIDER_NAMES, ProviderConfigurationError, get_settings
from .workbooks import (
    MAX_UPLOAD_BYTES,
    WorkbookError,
    imported_rules,
    load_rules,
    read_workbook,
    select_requirements,
)

ROOT = Path(__file__).resolve().parents[1]
REPORTS_DIR = ROOT / "outputs" / "reviews"
load_dotenv(ROOT / ".env")
TTL_SECONDS = 2 * 60 * 60
MAX_WORKBOOKS = 10
MAX_REVIEWS = 10
MAX_ACTIVE_REVIEWS = 3


def provider_settings(provider=None):
    try:
        return get_settings(provider)
    except ProviderConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


def get_rules():
    try:
        return load_rules(ROOT / "misc" / "rules.xlsx")
    except WorkbookError as exc:
        raise HTTPException(503, str(exc)) from exc


def sample_path():
    paths = sorted((ROOT / "inputs").glob("*.xlsx"))
    return paths[0] if paths else None


class Store:
    def __init__(self):
        self.workbooks = {}
        self.reviews = {}
        self.tasks = {}
        self.call_logs = {}
        self.states = {}

    def prune(self):
        cutoff = time.monotonic() - TTL_SECONDS
        self.workbooks = {key: value for key, value in self.workbooks.items() if value[0] >= cutoff}
        self.reviews = {
            key: value
            for key, value in self.reviews.items()
            if value[0] >= cutoff or value[1]["status"] in {"queued", "running"}
        }
        self.call_logs = {key: value for key, value in self.call_logs.items() if key in self.reviews}
        self.states = {key: value for key, value in self.states.items() if key in self.reviews}

    def add_workbook(self, workbook):
        self.prune()
        while len(self.workbooks) >= MAX_WORKBOOKS:
            del self.workbooks[next(iter(self.workbooks))]
        key = uuid4().hex
        self.workbooks[key] = (time.monotonic(), workbook)
        return workbook.describe(key)

    def workbook(self, key):
        self.prune()
        entry = self.workbooks.get(key)
        if entry is None:
            raise HTTPException(404, "This workbook has expired. Upload it again.")
        self.workbooks[key] = (time.monotonic(), entry[1])
        return entry[1]

    def review(self, key):
        self.prune()
        entry = self.reviews.get(key)
        if entry is None:
            raise HTTPException(404, "This review has expired or does not exist.")
        self.reviews[key] = (time.monotonic(), entry[1])
        return entry[1]


store = Store()


@asynccontextmanager
async def lifespan(app):
    app.state.provider_slots = {"jev": asyncio.Semaphore(3), "ollama": asyncio.Semaphore(1)}
    app.state.ollama_pull_lock = asyncio.Lock()
    yield
    tasks = list(store.tasks.values())
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Reqcheck", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def limit_upload_request(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/api/workbooks":
        length = request.headers.get("content-length")
        if length is not None:
            try:
                too_large = int(length) > MAX_UPLOAD_BYTES + 65536
            except ValueError:
                return JSONResponse({"detail": "Invalid upload size."}, status_code=400)
            if too_large:
                return JSONResponse({"detail": "The workbook must be no larger than 10 MB."}, status_code=413)
    return await call_next(request)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/config")
def config(provider: Literal["jev", "ollama"] | None = None):
    selected = provider_settings(provider)
    providers = []
    for provider_id, name in PROVIDER_NAMES.items():
        try:
            providers.append(get_settings(provider_id).public())
        except ProviderConfigurationError:
            providers.append({"id": provider_id, "name": name, "model": "", "configured": False})
    return {
        "provider_id": selected.id,
        "provider": selected.name,
        "model": selected.model,
        "configured": selected.configured,
        "setup_message": selected.setup_message,
        "providers": providers,
        "rules": get_rules(),
        "sample_available": sample_path() is not None,
        "base_url": selected.base_url if selected.id == "ollama" else None,
        "policy_defaults": scoring.DEFAULT_POLICY,
        "uncertainty_defaults": {
            "min_confidence": 0.6,
            "min_probability": 0.65,
            "validation_status": "unvalidated",
        },
    }


@app.get("/api/ollama/models")
async def ollama_models(base_url: str | None = None):
    settings = selected_settings("ollama", base_url=base_url)
    async with OllamaModelManager(settings) as manager:
        models = await manager.list_models()
    return {"models": models, "default_model": settings.model}


class PullModelRequest(BaseModel):
    model: str = Field(min_length=1, max_length=256)
    base_url: str | None = Field(default=None, max_length=2048)


class PullModelResponse(StreamingResponse):
    def __init__(self, content, lock):
        super().__init__(
            content,
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.pull_lock = lock

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                await self.body_iterator.aclose()
            finally:
                # Also runs if the client disconnects before the body starts.
                self.pull_lock.release()


@app.post("/api/ollama/pull")
async def pull_ollama_model(request: PullModelRequest):
    name = validate_model_name(request.model)
    settings = selected_settings("ollama", base_url=request.base_url)
    lock = app.state.ollama_pull_lock
    if lock.locked():
        raise HTTPException(409, "Another Ollama model is being pulled. Wait for it to finish.")
    await lock.acquire()

    async def progress():
        async with OllamaModelManager(settings) as manager:
            async for event in manager.pull_model(name):
                yield json.dumps(event, separators=(",", ":")) + "\n"

    return PullModelResponse(progress(), lock)


@app.post("/api/workbooks")
async def upload_workbook(file: Annotated[UploadFile, File()]):
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        workbook = await asyncio.to_thread(read_workbook, data, file.filename or "workbook.xlsx")
        return store.add_workbook(workbook)
    except WorkbookError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        await file.close()


@app.post("/api/workbooks/sample")
async def import_sample():
    path = sample_path()
    if path is None:
        raise HTTPException(404, "No sample workbook is available in inputs/.")
    try:
        if path.stat().st_size > MAX_UPLOAD_BYTES:
            raise WorkbookError("The sample workbook exceeds the 10 MB import limit.")
        workbook = await asyncio.to_thread(read_workbook, path.read_bytes(), path.name)
        return store.add_workbook(workbook)
    except WorkbookError as exc:
        raise HTTPException(400, str(exc)) from exc


class ReviewRequest(BaseModel):
    workbook_id: str = Field(min_length=1, max_length=64)
    sheet_name: str = Field(min_length=1, max_length=100)
    text_column: str = Field(min_length=1, max_length=4)
    id_column: str | None = Field(default=None, max_length=4)
    type_column: str | None = Field(default=None, max_length=4)
    provider: Literal["jev", "ollama"] | None = None
    model: str | None = Field(default=None, min_length=1, max_length=256)
    base_url: str | None = Field(default=None, max_length=2048)
    context: dict = Field(default_factory=dict)
    policy: dict = Field(default_factory=dict)
    uncertainty: dict = Field(default_factory=dict)
    compare: bool = False
    comparison_model: str | None = Field(default=None, max_length=256)
    requirement_index: int | None = Field(default=None, ge=0)


def selected_settings(provider=None, model=None, base_url=None):
    settings = provider_settings(provider)
    if model:
        if settings.id == "ollama":
            model = validate_model_name(model)
        settings = replace(settings, model=model)
    if base_url:
        try:
            parsed = urlsplit(base_url)
            _ = parsed.port  # Access validates the port and can raise ValueError.
        except ValueError as exc:
            raise HTTPException(400, "Enter a valid Ollama server URL and port.") from exc
        if (
            settings.id != "ollama"
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise HTTPException(
                400, "Enter an Ollama HTTP(S) server URL without credentials, query or fragment."
            )
        settings = replace(settings, base_url=base_url.rstrip("/"))
    return settings


class ConnectionRequest(BaseModel):
    provider: Literal["jev", "ollama"]
    model: str | None = Field(default=None, max_length=256)
    base_url: str | None = Field(default=None, max_length=2048)


@app.post("/api/providers/test")
async def test_provider(request: ConnectionRequest):
    settings = selected_settings(request.provider, request.model, request.base_url)
    if not settings.configured:
        raise HTTPException(503, settings.setup_message)
    try:
        async with create_provider(settings) as provider, app.state.provider_slots[settings.id]:
            return await provider.check_connection()
    except Exception as exc:
        raise HTTPException(503, scoring.safe_provider_error(exc, settings.name)) from exc


def prepare_review(request, run_id):
    workbook = store.workbook(request.workbook_id)
    try:
        requirements = select_requirements(
            workbook, request.sheet_name, request.text_column, request.id_column, request.type_column
        )
        rules = imported_rules(workbook)
        source = (
            "uploaded workbook Rules sheet" if rules else "server misc/rules.xlsx (no Rules sheet supplied)"
        )
        rules = rules or get_rules()
        engine = scoring.EvaluationEngine(
            requirements,
            rules,
            context=request.context,
            policy=request.policy,
            uncertainty=request.uncertainty,
            run_id=run_id,
            metadata={"rules_source": source, "filename": workbook.filename},
        )
    except (WorkbookError, ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if request.requirement_index is not None:
        if request.requirement_index >= len(requirements):
            raise HTTPException(400, "The selected requirement does not exist.")
        targets = [requirements[request.requirement_index]]
    else:
        targets = requirements
    return workbook, requirements, targets, rules, source, engine


@app.post("/api/previews")
async def preview_review(request: ReviewRequest):
    _, _, targets, rules, source, engine = prepare_review(request, uuid4().hex)
    if not targets:
        raise HTTPException(400, "No requirements were selected.")
    index = 0
    settings = selected_settings(request.provider, request.model, request.base_url)
    provider = create_provider(settings)
    engine.metadata["provider_identity"] = engine.provider_identity(provider)
    engine.metadata["cache_identity"] = engine.cache_identity(provider)
    try:
        requests = engine.preview(targets[index], provider)
    except scoring.ScoringError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "requirement": targets[index],
        "requests": requests,
        "metadata": engine.metadata,
        "rules": rules,
        "rules_source": source,
    }


async def run_review(job, requirements, rules, settings, engine=None, retry=False):
    engine = engine or store.states[job["id"]]["engine"]
    job["status"] = "running"
    comparison_settings = store.states.get(job["id"], {}).get("comparison_settings")
    call_log = CallLog(
        [settings.api_key, comparison_settings.api_key] if comparison_settings else settings.api_key
    )
    store.call_logs[job["id"]] = call_log
    queue = asyncio.Queue()
    for index, requirement in enumerate(requirements):
        queue.put_nowait((index, requirement))
    result_slots = dict(enumerate(job["results"]))
    done_indices = set()
    final_status = "failed"

    async def worker(client):
        while not queue.empty():
            index, requirement = queue.get_nowait()
            try:
                async with app.state.provider_slots[settings.id]:
                    with call_log.bind(requirement):
                        result = await engine.evaluate(
                            client, requirement, previous=result_slots.get(index) if retry else None
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = scoring.safe_provider_error(exc, settings.name)
                result = engine.unresolved(requirement, error)
            result_slots[index] = result
            job["results"] = [result_slots[i] for i in sorted(result_slots)]
            done_indices.add(index)
            job["completed"] = len(done_indices)
            job["metadata"] = engine.metadata
            await save_checkpoint(job)
            queue.task_done()

    try:
        async with create_provider(settings) as client:
            # A failed connectivity/capability check leaves model checks unresolved.
            # The shared evaluator still performs the objective local checks.
            try:
                async with app.state.provider_slots[settings.id]:
                    job["connection"] = await client.check_connection()
            except Exception as exc:
                message = scoring.safe_provider_error(exc, settings.name)
                checked_client = client

                class Unreachable:
                    id, name, model = settings.id, settings.name, settings.model

                    def __init__(self):
                        self.settings = settings
                        self.resolved_model = getattr(checked_client, "resolved_model", None)
                        self.model_digest = getattr(checked_client, "model_digest", None)

                    async def assess(self, **kwargs):
                        raise ProviderError(message)

                client = Unreachable()
            engine.metadata["provider_identity"] = engine.provider_identity(client)
            engine.metadata["cache_identity"] = engine.cache_identity(client)
            await asyncio.gather(
                *(worker(client) for _ in range(min(settings.concurrency, len(requirements))))
            )
        final_status = "completed"
        unresolved = sum(r.get("unresolved_count", 0) for r in job["results"])
        job["error"] = (
            f"{unresolved} checks remain unresolved. Review their context or technical errors."
            if unresolved
            else None
        )
        if job.get("compare"):
            await run_comparison(job, requirements, rules, retry=retry)
    except asyncio.CancelledError:
        final_status = "cancelled"
        job["error"] = "Review stopped. Completed results are still available."
    except Exception as exc:
        final_status = "failed"
        job["error"] = scoring.safe_provider_error(exc, settings.name)
    finally:
        if job["results"]:
            job["report_saving"] = True
            try:
                save_task = asyncio.create_task(
                    asyncio.to_thread(reports.save_report, job, REPORTS_DIR, final_status)
                )
                try:
                    await asyncio.shield(save_task)
                except asyncio.CancelledError:
                    # A save already in progress finishes atomically during shutdown.
                    await save_task
                job["report_ready"] = True
            except Exception:
                job["export_error"] = (
                    "The Excel report could not be saved. JSON and CSV results are still available."
                )
            finally:
                job["report_saving"] = False
        job["status"] = final_status
        await save_checkpoint(job)
        store.tasks.pop(job["id"], None)


async def save_checkpoint(job):
    """Persist the same shared export contract; it contains no provider credentials."""
    directory = ROOT / "outputs" / "checkpoints"

    def save(content):
        directory.mkdir(parents=True, exist_ok=True)
        destination = directory / f"{job['id']}.json"
        temporary = directory / f".{job['id']}.tmp"
        temporary.write_bytes(content)
        temporary.replace(destination)

    try:
        state = store.states.get(job["id"], {})
        lock = state.setdefault("checkpoint_lock", asyncio.Lock())
        async with lock:
            await asyncio.to_thread(save, reports.export_json(job))
    except OSError:
        job["checkpoint_error"] = (
            "Checkpoint could not be saved; download the available results before closing the server."
        )


async def run_comparison(job, requirements, rules, retry=False):
    state = store.states[job["id"]]
    settings = state["comparison_settings"]
    engine = state["engine"]
    previous = job.get("comparison_results", []) if retry else []
    job["comparison_results"] = previous or [
        engine.unresolved(req, "COMPARISON_PENDING") for req in requirements
    ]
    job["comparison_completed"] = 0
    async with create_provider(settings) as provider:
        try:
            async with app.state.provider_slots[settings.id]:
                job["comparison_connection"] = await provider.check_connection()
            engine.metadata["comparison_provider_identity"] = engine.provider_identity(provider)
            engine.metadata["comparison_cache_identity"] = engine.cache_identity(provider)
        except Exception as exc:
            job["comparison_error"] = scoring.safe_provider_error(exc, settings.name)
            checked_provider = provider
            message = job["comparison_error"]

            class UnreachableComparison:
                id, name, model = settings.id, settings.name, settings.model

                def __init__(self):
                    self.settings = settings
                    self.resolved_model = getattr(checked_provider, "resolved_model", None)
                    self.model_digest = getattr(checked_provider, "model_digest", None)

                async def assess(self, **kwargs):
                    raise ProviderError(message)

            provider = UnreachableComparison()
        engine.metadata["comparison_provider_identity"] = engine.provider_identity(provider)
        engine.metadata["comparison_cache_identity"] = engine.cache_identity(provider)
        for index, req in enumerate(requirements):
            async with app.state.provider_slots[settings.id]:
                with store.call_logs[job["id"]].bind(req):
                    job["comparison_results"][index] = await engine.evaluate(
                        provider, req, previous=previous[index] if index < len(previous) else None
                    )
            job["comparison_completed"] = index + 1
            await save_checkpoint(job)
    job["comparison"] = scoring.comparison(job["results"], job["comparison_results"])


@app.post("/api/reviews", status_code=202)
async def create_review(request: ReviewRequest):
    settings = selected_settings(request.provider, request.model, request.base_url)
    if not settings.configured:
        raise HTTPException(503, settings.setup_message)
    if settings.id == "ollama":
        async with OllamaModelManager(settings) as manager:
            installed_model = await manager.validate_model(settings.model)
        settings = replace(settings, model=installed_model)
    key = uuid4().hex
    workbook, _, requirements, rules, source, engine = prepare_review(request, key)
    identity_provider = create_provider(settings)
    engine.metadata["provider_identity"] = engine.provider_identity(identity_provider)
    engine.metadata["cache_identity"] = engine.cache_identity(identity_provider)
    comparison_settings = None
    if request.compare:
        other = "ollama" if settings.id == "jev" else "jev"
        comparison_settings = selected_settings(other, request.comparison_model)
        if not comparison_settings.configured:
            raise HTTPException(503, comparison_settings.setup_message)
        comparison_provider = create_provider(comparison_settings)
        engine.metadata["comparison_provider_identity"] = engine.provider_identity(comparison_provider)
        engine.metadata["comparison_cache_identity"] = engine.cache_identity(comparison_provider)
    store.prune()
    active = sum(value[1]["status"] in {"queued", "running"} for value in store.reviews.values())
    if active >= MAX_ACTIVE_REVIEWS:
        raise HTTPException(429, "Three reviews are already running. Wait for one to finish.")
    while len(store.reviews) >= MAX_REVIEWS:
        removable = next(
            (key for key, value in store.reviews.items() if value[1]["status"] not in {"queued", "running"}),
            None,
        )
        if removable is None:
            raise HTTPException(429, "Review capacity reached. Try again shortly.")
        del store.reviews[removable]
        store.call_logs.pop(removable, None)
        store.states.pop(removable, None)
    job = {
        "id": key,
        "status": "queued",
        "filename": workbook.filename,
        "total": len(requirements),
        "completed": 0,
        "error": None,
        "results": [engine.unresolved(req, "NOT_STARTED") for req in requirements],
        "created_at": datetime.now(UTC).isoformat(),
        "provider_id": settings.id,
        "provider": settings.name,
        "model": settings.model,
        "metadata": engine.metadata,
        "rules_source": source,
        "issues": [
            *getattr(workbook, "issues", []),
            *(issue for req in requirements for issue in req.get("issues", [])),
        ],
        "compare": request.compare,
        "comparison_provider": comparison_settings.id if comparison_settings else None,
        "comparison_model": comparison_settings.model if comparison_settings else None,
        "rules": rules,
        "report_ready": False,
        "report_saving": False,
        "export_error": None,
        "report_filename": reports.report_filename(key),
    }
    store.reviews[key] = (time.monotonic(), job)
    store.states[key] = {
        "engine": engine,
        "requirements": requirements,
        "settings": settings,
        "comparison_settings": comparison_settings,
    }
    task = asyncio.create_task(run_review(job, requirements, rules, settings, engine))
    store.tasks[key] = task
    return {"id": key}


@app.post("/api/reviews/{review_id}/retry", status_code=202)
async def retry_review(review_id: str):
    job = store.review(review_id)
    if job["status"] in {"queued", "running"}:
        raise HTTPException(409, "Wait for the current run to stop before retrying.")
    state = store.states.get(review_id)
    if state is None:
        raise HTTPException(404, "The retry state expired; start a new review.")
    active = sum(entry[1]["status"] in {"queued", "running"} for entry in store.reviews.values())
    if active >= MAX_ACTIVE_REVIEWS:
        raise HTTPException(429, "Three reviews are already running. Wait for one to finish.")
    job.update(status="queued", completed=0, error=None)
    store.tasks[review_id] = asyncio.create_task(
        run_review(job, state["requirements"], job["rules"], state["settings"], state["engine"], retry=True)
    )
    return {"id": review_id}


@app.get("/api/reviews/{review_id}")
async def get_review(review_id: str):
    return store.review(review_id)


@app.get("/api/reviews/{review_id}/calls")
async def review_calls(review_id: str):
    store.review(review_id)
    log = store.call_logs.get(review_id)
    return log.summaries() if log else {"calls": [], "omitted": 0}


@app.get("/api/reviews/{review_id}/calls/{call_id}")
async def review_call(review_id: str, call_id: int):
    store.review(review_id)
    log = store.call_logs.get(review_id)
    if log is None or call_id < 1 or call_id > len(log.calls):
        raise HTTPException(404, "API call not found.")
    return {key: value for key, value in log.calls[call_id - 1].items() if key != "_started"}


@app.post("/api/reviews/{review_id}/cancel")
async def cancel_review(review_id: str):
    job = store.review(review_id)
    if job["status"] in {"queued", "running"}:
        task = store.tasks.get(review_id)
        if task:
            if not job.get("report_saving"):
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            store.tasks.pop(review_id, None)
        if job["status"] in {"queued", "running"}:
            job["status"] = "cancelled"
            job["error"] = "Review stopped. Completed results are still available."
            # A task cancelled before its first instruction never enters its
            # finalizer. Still make the complete UNKNOWN records downloadable.
            if job["results"] and not job.get("report_ready"):
                try:
                    await asyncio.to_thread(reports.save_report, job, REPORTS_DIR, "cancelled")
                    job["report_ready"] = True
                except Exception:
                    job["export_error"] = (
                        "The Excel report could not be saved. JSON and CSV results are still available."
                    )
            await save_checkpoint(job)
    return job


@app.get("/api/reviews/{review_id}/export.xlsx")
async def download_excel_report(review_id: str):
    try:
        path = reports.report_path(REPORTS_DIR, review_id)
    except ValueError as exc:
        raise HTTPException(404, "Excel report not found.") from exc
    if not path.is_file():
        raise HTTPException(404, "The Excel report is not available yet.")
    return FileResponse(path, media_type=reports.XLSX_MEDIA_TYPE, filename=reports.report_filename(review_id))


@app.get("/api/reviews/{review_id}/export.json")
async def export_review_json(review_id: str):
    return Response(
        reports.export_json(store.review(review_id)),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="requirement-review.json"'},
    )


@app.get("/api/reviews/{review_id}/export")
async def export_review(review_id: str):
    job = store.review(review_id)
    return Response(
        content=reports.export_csv(job),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="requirement-review.csv"'},
    )


UI_DIST = ROOT / "ui" / "dist"
if (UI_DIST / "index.html").exists():
    assets = UI_DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", include_in_schema=False)
    def ui():
        return FileResponse(UI_DIST / "index.html")

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon():
        path = UI_DIST / "favicon.svg"
        if not path.exists():
            raise HTTPException(404, "Icon not found.")
        return FileResponse(path, media_type="image/svg+xml")
