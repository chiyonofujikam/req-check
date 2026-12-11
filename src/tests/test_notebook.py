"""Notebook wiring and setup behavior; no Colab or live model required."""

import ast
import asyncio
import base64
import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import httpx
import pytest
from openpyxl import load_workbook

from src import colab_runtime, reports
from src.providers.ollama import OllamaProvider
from src.scoring import POLICY_VERSION, EvaluationEngine, canonical
from src.settings import ProviderSettings
from src.tests.rule_fixtures import CANONICAL

NOTEBOOK = Path(__file__).resolve().parents[2] / "collab" / "reqcheck_ollama_colab.ipynb"


def test_notebook_cells_compile_and_use_shared_engine():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    sources = []
    for index, cell in enumerate(notebook["cells"]):
        if cell["cell_type"] != "code":
            continue
        source = "".join(cell["source"])
        compile(source, f"colab-cell-{index}", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        assert cell["outputs"] == []
        assert cell["execution_count"] is None
        sources.append(source)
    source = "\n".join(sources)
    imports = {
        (node.module, alias.name)
        for cell_source in sources
        for node in ast.walk(ast.parse(cell_source))
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    assert ("src.scoring", "EvaluationEngine") in imports
    assert all(
        ("src.workbooks", name) in imports
        for name in ("read_workbook", "select_requirements", "imported_rules")
    )
    assert "await engine.run(provider" in source
    assert "engine.preview(requirements[PREVIEW_INDEX], provider)" in source
    assert "await provider.check_connection()" in source
    assert 'id="ollama"' in source
    assert "TYPESAFE_API_KEY" not in source
    assert 'id="jev"' not in source
    assert "/chat" not in source
    assert "class EvaluationEngine" not in source
    assert "def score_requirement" not in source
    assert "100 -" not in source
    assert "rule_catalogue.json" not in source
    assert "rule_specs.py" in source
    assert "UPLOAD_CONTEXT" not in source
    assert "CONTEXT_PATH" not in source
    assert "context=context" not in source
    assert "POLICY_VERSION" in source
    assert 'reports.save_report(job, output_dir, job["status"])' in source


def test_notebook_bundles_current_shared_decisions_and_excel_exporter():
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    bundle_cell = next(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code" and "NOTEBOOK_BUNDLE_BASE64 = " in "".join(cell["source"])
    )
    assignments = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in ast.parse(bundle_cell).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id.startswith("NOTEBOOK_BUNDLE_")
    }
    content = base64.b64decode(assignments["NOTEBOOK_BUNDLE_BASE64"], validate=True)
    assert hashlib.sha256(content).hexdigest() == assignments["NOTEBOOK_BUNDLE_SHA256"]
    with ZipFile(BytesIO(content)) as archive:
        manifest = assignments["NOTEBOOK_BUNDLE_MANIFEST"]
        assert set(archive.namelist()) == set(manifest)
        for name, expected in manifest.items():
            source = archive.read(name)
            assert len(source) == expected["bytes"]
            assert hashlib.sha256(source).hexdigest() == expected["sha256"]
        for name in ("src/reports.py", "src/decisions.py", "src/scoring.py", "src/providers/native.py"):
            bundled_source = archive.read(name).decode("utf-8").replace("\r\n", "\n")
            assert bundled_source == (NOTEBOOK.parent.parent / name).read_text(encoding="utf-8")


def test_notebook_interrupted_review_exports_every_requirement(tmp_path, monkeypatch):
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    orchestration = next(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code" and "async def run_review(" in "".join(cell["source"])
    )
    namespace = {
        "Path": Path,
        "json": json,
        "canonical": canonical,
        "asdict": asdict,
        "identity": lambda value: "test-identity",
        "NOTEBOOK_BUNDLE_SHA256": "test-bundle",
        "OllamaProvider": OllamaProvider,
        "EvaluationEngine": EvaluationEngine,
        "datetime": datetime,
        "UTC": UTC,
        "asyncio": asyncio,
        "reports": reports,
    }
    exec(compile(orchestration, "notebook-orchestration", "exec"), namespace)

    class TestProvider:
        def __init__(self, settings, **kwargs):
            self.settings = settings
            self.id, self.model = settings.id, settings.model

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def check_connection(self):
            return {"ok": True}

    async def interrupted_run(self, provider, **kwargs):
        raise asyncio.CancelledError

    namespace["NotebookOllamaProvider"] = TestProvider
    monkeypatch.setattr(EvaluationEngine, "run", interrupted_run)
    settings = ProviderSettings(
        id="ollama", name="Ollama", model="test-model", base_url="http://unused:11434", api_key=""
    )
    requirements = [
        {
            "id": "DUPLICATE",
            "text": f"The sensor shall display value {row}.",
            "sheet": "Requirements",
            "row": row,
        }
        for row in (2, 3)
    ]
    rules = [{key: CANONICAL["R1"][key] for key in ("id", "description", "weight")}]
    job = asyncio.run(namespace["run_review"](requirements, rules, settings, tmp_path))
    assert job["status"] == "interrupted"
    assert len(job["results"]) == len(requirements)
    workbook = load_workbook(tmp_path / f"{job['id']}.xlsx")
    try:
        matrix = workbook["Requirement matrix"]
        assert matrix.max_row == 3
        assert [matrix.cell(row, 1).value for row in (2, 3)] == ["DUPLICATE", "DUPLICATE"]
        assert [matrix.cell(row, 4).value for row in (2, 3)] == [2, 3]
        for row in (2, 3):
            assert matrix.cell(row, 5).value.startswith("Applied weight: Unresolved\nResult: UNKNOWN\n")
    finally:
        workbook.close()


def test_notebook_preview_executes_with_current_shared_request_format(tmp_path):
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    preview_cell = next(
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell["cell_type"] == "code" and "PREVIEW_INDEX = " in "".join(cell["source"])
    )
    settings = ProviderSettings(
        id="ollama", name="Ollama", model="test-model", base_url="http://unused:11434", api_key=""
    )

    class PreviewProvider:
        model = settings.model

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    provider = PreviewProvider()
    provider.settings = settings
    requirement = {
        "id": "REQ_1",
        "text": "The sensor shall display the temperature.",
        "sheet": "Requirements",
        "row": 2,
    }
    rules = [
        {key: CANONICAL[rule_id][key] for key in ("id", "description", "weight")}
        for rule_id in ("R1", "R6", "R30")
    ]
    displayed = []
    namespace = {
        "Path": Path,
        "RUNTIME_DIRECTORY": tmp_path,
        "settings": settings,
        "requirements": [requirement],
        "rules": rules,
        "EvaluationEngine": EvaluationEngine,
        "POLICY_VERSION": POLICY_VERSION,
        "create_provider": lambda _: provider,
        "display": displayed.append,
        "JSON": lambda value: value,
    }
    code = compile(preview_cell, "notebook-preview", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    asyncio.run(eval(code, namespace))
    requests = namespace["requests"]
    assert requests and displayed[0] == requests
    for request in requests:
        assert set(request) == {"model", "state", "questions"}
        assert request["state"] == {
            "target": {"id": requirement["id"], "text": requirement["text"], "source": "requirement"}
        }
        assert all(set(question) == {"type", "criteria"} for question in request["questions"].values())
        assert all(
            set(question["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
            for question in request["questions"].values()
        )
    assert "R30" not in {rule_id for request in requests for rule_id in request["questions"]}
    decisions, _ = namespace["engine"]._decisions(requirement)
    assert decisions["R30"]["reason_code"] == "REQUIREMENT_ISOLATION"


def resources(*, disk=50, ram=32, gpu=16):
    return {"disk_available_gib": disk, "ram_available_gib": ram, "gpus": [{"free_gib": gpu}] if gpu else []}


def test_resource_guards_and_explicit_cpu_selection():
    assert "GPU" in colab_runtime.check_download_resources(resources())
    with pytest.raises(RuntimeError, match="disk"):
        colab_runtime.check_download_resources(resources(disk=5))
    with pytest.raises(RuntimeError, match="No GPU"):
        colab_runtime.check_download_resources(resources(gpu=0))
    assert "CPU" in colab_runtime.check_download_resources(resources(gpu=0), allow_cpu=True)
    with pytest.raises(RuntimeError, match="RAM"):
        colab_runtime.check_download_resources(resources(gpu=0, ram=8), allow_cpu=True)


def test_insufficient_resources_prevent_model_download(monkeypatch):
    requests = []
    original = httpx.AsyncClient

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(200, json={"models": []})

    monkeypatch.setattr(
        colab_runtime.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs),
    )
    with pytest.raises(RuntimeError, match="disk"):
        asyncio.run(
            colab_runtime.ensure_model(
                "http://127.0.0.1:11434", "nimble", download=True, hardware=resources(disk=1)
            )
        )
    assert requests == ["/api/tags"]


def test_remote_pull_requires_explicit_opt_in(monkeypatch):
    requests = []
    original = httpx.AsyncClient

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(200, json={"models": []})

    monkeypatch.setattr(
        colab_runtime.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs),
    )
    with pytest.raises(RuntimeError, match="ALLOW_REMOTE_PULL"):
        asyncio.run(colab_runtime.ensure_model("http://ollama.example:11434", "nimble", download=True))
    assert requests == ["/api/tags"]


def test_existing_model_needs_no_download(monkeypatch):
    original = httpx.AsyncClient

    def respond(request):
        assert request.url.path == "/api/tags"
        return httpx.Response(200, json={"models": [{"name": "nimble:latest"}]})

    monkeypatch.setattr(
        colab_runtime.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs),
    )
    assert asyncio.run(colab_runtime.ensure_model("http://localhost:11434", "nimble")) == "nimble:latest"
