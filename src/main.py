"""Local, single-process review service. All uploaded data expires in memory."""

import asyncio
from contextlib import asynccontextmanager
import csv
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import time
from typing import Literal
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
from .settings import PROVIDER_NAMES, ProviderConfigurationError, get_settings
from .workbooks import MAX_UPLOAD_BYTES, WorkbookError, load_rules, read_workbook, select_requirements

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

    def prune(self):
        cutoff = time.monotonic() - TTL_SECONDS
        self.workbooks = {key: value for key, value in self.workbooks.items() if value[0] >= cutoff}
        self.reviews = {key: value for key, value in self.reviews.items() if value[0] >= cutoff or value[1]["status"] in {"queued", "running"}}
        self.call_logs = {key: value for key, value in self.call_logs.items() if key in self.reviews}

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
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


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
    return {"provider_id": selected.id, "provider": selected.name, "model": selected.model,
            "configured": selected.configured, "setup_message": selected.setup_message, "providers": providers,
            "rules": get_rules(), "sample_available": sample_path() is not None}


@app.get("/api/ollama/models")
async def ollama_models():
    settings = provider_settings("ollama")
    async with OllamaModelManager(settings) as manager:
        models = await manager.list_models()
    return {"models": models, "default_model": settings.model}


class PullModelRequest(BaseModel):
    model: str = Field(min_length=1, max_length=256)


class PullModelResponse(StreamingResponse):
    def __init__(self, content, lock):
        super().__init__(content, media_type="application/x-ndjson",
                         headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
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
    settings = provider_settings("ollama")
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
async def upload_workbook(file: UploadFile = File(...)):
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


async def run_review(job, requirements, rules, settings):
    job["status"] = "running"
    call_log = CallLog(settings.api_key)
    store.call_logs[job["id"]] = call_log
    queue = asyncio.Queue()
    for index, requirement in enumerate(requirements):
        queue.put_nowait((index, requirement))
    result_slots = {}
    fatal_error = None
    final_status = "failed"

    async def worker(client):
        nonlocal fatal_error
        while not queue.empty():
            index, requirement = queue.get_nowait()
            try:
                if fatal_error:
                    result = {**requirement, "score": None, "status": "failed", "error": fatal_error, "rules": []}
                else:
                    async with app.state.provider_slots[settings.id]:
                        with call_log.bind(requirement):
                            result = await scoring.score_requirement(client, requirement, rules)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = scoring.safe_provider_error(exc, settings.name)
                if scoring.is_fatal_error(exc):
                    fatal_error = error
                result = {**requirement, "score": None, "status": "failed", "error": error, "rules": []}
            result_slots[index] = result
            job["results"] = [result_slots[i] for i in sorted(result_slots)]
            job["completed"] = len(result_slots)
            queue.task_done()

    try:
        async with scoring.make_client(settings) as client:
            await asyncio.gather(*(worker(client) for _ in range(min(settings.concurrency, len(requirements)))))
        failures = sum(r["status"] == "failed" for r in job["results"])
        final_status = "failed" if failures == len(requirements) else "completed"
        job["error"] = (job["results"][0]["error"] if failures == len(requirements) else
                        f"{failures} requirement(s) could not be scored. Their errors are shown below." if failures else None)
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
                save_task = asyncio.create_task(asyncio.to_thread(reports.save_report, job, REPORTS_DIR, final_status))
                try:
                    await asyncio.shield(save_task)
                except asyncio.CancelledError:
                    # A save already in progress finishes atomically during shutdown.
                    await save_task
                job["report_ready"] = True
            except Exception:
                job["export_error"] = "The Excel report could not be saved. Your review scores are still available."
            finally:
                job["report_saving"] = False
        job["status"] = final_status
        store.tasks.pop(job["id"], None)


@app.post("/api/reviews", status_code=202)
async def create_review(request: ReviewRequest):
    settings = provider_settings(request.provider)
    if not settings.configured:
        raise HTTPException(503, settings.setup_message)
    if request.model is not None:
        if settings.id != "ollama":
            raise HTTPException(400, "Model selection is available for the Ollama provider.")
        async with OllamaModelManager(settings) as manager:
            model = await manager.validate_model(request.model)
        settings = replace(settings, model=model)
    workbook = store.workbook(request.workbook_id)
    try:
        requirements = select_requirements(workbook, request.sheet_name, request.text_column, request.id_column, request.type_column)
    except WorkbookError as exc:
        raise HTTPException(400, str(exc)) from exc
    rules = get_rules()
    store.prune()
    active = sum(value[1]["status"] in {"queued", "running"} for value in store.reviews.values())
    if active >= MAX_ACTIVE_REVIEWS:
        raise HTTPException(429, "Three reviews are already running. Wait for one to finish.")
    while len(store.reviews) >= MAX_REVIEWS:
        removable = next((key for key, value in store.reviews.items() if value[1]["status"] not in {"queued", "running"}), None)
        if removable is None:
            raise HTTPException(429, "Review capacity reached. Try again shortly.")
        del store.reviews[removable]
        store.call_logs.pop(removable, None)
    key = uuid4().hex
    job = {"id": key, "status": "queued", "filename": workbook.filename, "total": len(requirements), "completed": 0,
           "error": None, "results": [], "created_at": datetime.now(timezone.utc).isoformat(),
           "provider_id": settings.id, "provider": settings.name, "model": settings.model,
           "rules": rules, "report_ready": False, "report_saving": False,
           "export_error": None, "report_filename": reports.report_filename(key)}
    store.reviews[key] = (time.monotonic(), job)
    task = asyncio.create_task(run_review(job, requirements, rules, settings))
    store.tasks[key] = task
    return {"id": key}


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
    return job


def safe_csv(value):
    value = str(value if value is not None else "")
    # Prevent Excel from interpreting uploaded text or model output as a formula.
    if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@app.get("/api/reviews/{review_id}/export.xlsx")
async def download_excel_report(review_id: str):
    try:
        path = reports.report_path(REPORTS_DIR, review_id)
    except ValueError as exc:
        raise HTTPException(404, "Excel report not found.") from exc
    if not path.is_file():
        raise HTTPException(404, "The Excel report is not available yet.")
    return FileResponse(path, media_type=reports.XLSX_MEDIA_TYPE, filename=reports.report_filename(review_id))


@app.get("/api/reviews/{review_id}/export")
async def export_review(review_id: str):
    job = store.review(review_id)
    output = StringIO(newline="")
    writer = csv.writer(output)
    rule_ids = [rule["id"] for rule in job["rules"]]
    writer.writerow([safe_csv(value) for value in ["Requirement ID", "Sheet", "Row", "Requirement", "Quality score (1-10)", "Status", "Error", *rule_ids]])
    for result in job["results"]:
        scores = {rule["rule_id"]: rule["score"] for rule in result["rules"]}
        writer.writerow([safe_csv(value) for value in [result["id"], result["sheet"], result["row"], result["text"],
                          result["score"], result["status"], result["error"], *[scores.get(rule_id, "") for rule_id in rule_ids]]])
    return Response(content="\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="requirement-review.csv"'})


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
