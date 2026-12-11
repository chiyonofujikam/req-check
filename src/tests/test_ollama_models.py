"""Model management contracts against an in-memory Ollama HTTP server."""

import asyncio
import json
import threading
import time
from io import BytesIO

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import Workbook
from starlette.requests import ClientDisconnect

from src import main
from src.decisions import MODEL_STATUSES
from src.ollama_models import OllamaModelManager
from src.settings import get_settings


@pytest.fixture(autouse=True)
def model_environment(monkeypatch):
    monkeypatch.setenv("SCORING_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_MODEL", "kev:4b-q4_K_M")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434")
    monkeypatch.delenv("OLLAMA_TIMEOUT_SECONDS", raising=False)


class Chunks(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


def installed_model_response(request, capabilities=None):
    if request.url.path == "/api/tags":
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "kev:4b-q4_K_M", "size": 2700000000},
                    {"name": "tev1:0.8b-bf16", "size": 1600000000},
                    {"name": "qwen3:1.7b", "size": 1400000000},
                    {"name": "embeddinggemma:latest", "size": 621000000},
                ]
            },
        )
    assert request.url.path == "/api/show"
    model = json.loads(request.content)["model"]
    if capabilities is None:
        capabilities = (
            ["decision"]
            if model.startswith(("kev:", "tev1:"))
            else ["embedding"]
            if model.startswith("embeddinggemma:")
            else ["completion"]
        )
    return httpx.Response(200, json={"capabilities": capabilities})


def test_model_list_includes_only_installed_decision_models():
    requests = []

    def handler(request):
        requests.append(request)
        return installed_model_response(request)

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            return await manager.list_models()

    models = asyncio.run(run())
    assert {model["name"] for model in models} == {"kev:4b-q4_K_M", "tev1:0.8b-bf16"}
    assert all("decision" in model["capabilities"] for model in models)
    assert next(model for model in models if model["name"].startswith("kev:"))["size"] == 2700000000
    assert requests[0].method == "GET" and requests[0].url.path == "/api/tags"
    assert all("authorization" not in request.headers for request in requests)


def test_validation_normalizes_default_tag_without_changing_configured_model():
    requested = []

    def handler(request):
        assert request.url.path == "/api/show"
        requested.append(json.loads(request.content)["model"])
        return httpx.Response(200, json={"capabilities": ["decision"]})

    async def run():
        settings = get_settings("ollama")
        async with OllamaModelManager(settings, transport=httpx.MockTransport(handler)) as manager:
            assert await manager.validate_model("tev1") == "tev1:latest"
        assert settings.model == "kev:4b-q4_K_M"

    asyncio.run(run())
    assert requested == ["tev1:latest"]


def test_management_uses_native_api_when_scoring_base_has_v1_suffix(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.test:11434/v1")
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return installed_model_response(request)

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            assert await manager.list_models()
            assert await manager.validate_model("kev:4b-q4_K_M") == "kev:4b-q4_K_M"

    asyncio.run(run())
    assert all(path.startswith("/api/") for path in paths)


def test_remote_model_alias_cannot_be_used_for_a_local_review():
    async def run():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                200,
                json={
                    "capabilities": ["decision"],
                    "remote_host": "https://ollama.com",
                    "remote_model": "clef",
                },
            )
        )
        async with OllamaModelManager(get_settings("ollama"), transport=transport) as manager:
            with pytest.raises(HTTPException) as error:
                await manager.validate_model("my-cloud-alias:latest")
            assert error.value.status_code == 400

    asyncio.run(run())


@pytest.mark.parametrize(
    "status,capabilities,expected", [(404, [], 404), (200, ["completion", "tools"], 400)]
)
def test_validation_rejects_missing_models_and_general_chat_models(status, capabilities, expected):
    async def run():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                status, json={"capabilities": capabilities, "error": "SECRET upstream detail"}
            )
        )
        async with OllamaModelManager(get_settings("ollama"), transport=transport) as manager:
            with pytest.raises(HTTPException) as error:
                await manager.validate_model("qwen3:4b")
            assert error.value.status_code == expected
            assert "SECRET" not in error.value.detail

    asyncio.run(run())


def test_unreachable_ollama_produces_a_safe_actionable_error():
    def handler(request):
        raise httpx.ConnectError("SECRET credentials and private server detail", request=request)

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            with pytest.raises(HTTPException) as error:
                await manager.list_models()
            assert error.value.status_code == 503
            assert "Ollama" in error.value.detail
            assert "SECRET" not in error.value.detail

    asyncio.run(run())


def test_pull_preserves_progress_across_chunks_and_validates_before_success():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path == "/api/pull":
            assert json.loads(request.content) == {"model": "tev1:latest", "stream": True}
            return httpx.Response(
                200,
                stream=Chunks(
                    b'{"status":"pulling manifest"}\n{"sta',
                    b'tus":"pulling weights","total":100,"completed":25}\n',
                    b'{"status":"success"}\n',
                ),
            )
        assert request.url.path == "/api/show"
        assert json.loads(request.content)["model"] == "tev1:latest"
        return httpx.Response(200, json={"capabilities": ["decision"]})

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            return [event async for event in manager.pull_model("tev1")]

    events = asyncio.run(run())
    assert any(event.get("completed") == 25 and event.get("total") == 100 for event in events)
    assert events[-1] == {"status": "success", "model": "tev1:latest"}
    assert sum(event.get("status") == "success" for event in events) == 1
    assert paths == ["/api/pull", "/api/show"]


def test_pulled_chat_model_is_not_reported_as_ready_for_review():
    def handler(request):
        if request.url.path == "/api/pull":
            return httpx.Response(200, stream=Chunks(b'{"status":"success"}\n'))
        return httpx.Response(200, json={"capabilities": ["completion"]})

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            return [event async for event in manager.pull_model("qwen3:4b")]

    events = asyncio.run(run())
    assert events[-1].get("error")
    assert "decision" in events[-1]["error"].lower()
    assert not any(event.get("status") == "success" for event in events)


@pytest.mark.parametrize(
    "content",
    [
        b'{"status":"pulling manifest"}\n',
        b'{"error":"SECRET private upstream failure"}\n',
        b"not valid JSON\n",
        b'{"status":42}\n',
    ],
)
def test_incomplete_or_failed_pull_stream_never_becomes_success(content):
    def handler(request):
        assert request.url.path == "/api/pull"
        return httpx.Response(200, stream=Chunks(content))

    async def run():
        async with OllamaModelManager(
            get_settings("ollama"), transport=httpx.MockTransport(handler)
        ) as manager:
            return [event async for event in manager.pull_model("tev1:4b-q4_K_M")]

    events = asyncio.run(run())
    assert events[-1].get("error")
    assert "SECRET" not in events[-1]["error"]
    assert not any(event.get("status") == "success" for event in events)


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "store", main.Store())
    monkeypatch.setattr(main, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(
        main, "get_rules", lambda: [{"id": "R1", "description": "Use active voice.", "weight": 10}]
    )
    with TestClient(main.app) as client:
        yield client


def install_model_server(monkeypatch, handler):
    monkeypatch.setattr(
        main,
        "OllamaModelManager",
        lambda settings: OllamaModelManager(settings, transport=httpx.MockTransport(handler)),
    )


def upload_selection(api):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Requirements"
    sheet.append(["Requirement ID", "Content"])
    sheet.append(["REQ-1", "The screen shall display the current time."])
    stream = BytesIO()
    workbook.save(stream)
    workbook.close()
    response = api.post("/api/workbooks", files={"file": ("requirements.xlsx", stream.getvalue())})
    assert response.status_code == 200
    return {
        "workbook_id": response.json()["workbook_id"],
        "sheet_name": "Requirements",
        "text_column": "B",
        "id_column": "A",
    }


def test_model_api_lists_decision_models_and_returns_selected_default(api, monkeypatch):
    install_model_server(monkeypatch, installed_model_response)
    response = api.get("/api/ollama/models")
    assert response.status_code == 200
    assert response.json()["default_model"] == "kev:4b-q4_K_M"
    assert {model["name"] for model in response.json()["models"]} == {"kev:4b-q4_K_M", "tev1:0.8b-bf16"}


@pytest.mark.parametrize(
    "model", ["../kev", "https://ollama.com/kev", "kev:cloud", "kev:9b-cloud", "", "kev\nother"]
)
def test_pull_api_rejects_invalid_or_cloud_model_names_without_downloading(api, monkeypatch, model):
    def handler(request):
        pytest.fail("Invalid model names must not start a pull.")

    install_model_server(monkeypatch, handler)
    response = api.post("/api/ollama/pull", json={"model": model})
    assert response.status_code in {400, 422}


def test_pull_api_returns_ndjson_ready_event(api, monkeypatch):
    def handler(request):
        if request.url.path == "/api/pull":
            return httpx.Response(
                200, stream=Chunks(b'{"status":"pulling manifest"}\n{"status":"success"}\n')
            )
        return httpx.Response(200, json={"capabilities": ["decision"]})

    install_model_server(monkeypatch, handler)
    response = api.post("/api/ollama/pull", json={"model": "tev1:0.8b-bf16"})
    assert response.status_code == 200
    assert "application/x-ndjson" in response.headers["content-type"]
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1] == {"status": "success", "model": "tev1:0.8b-bf16"}
    assert not main.app.state.ollama_pull_lock.locked()


def test_parallel_pull_is_rejected_and_failed_pull_releases_the_slot(api, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    first_response = []

    class HeldChunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(0.01)
            yield b'{"error":"download failed"}\n'

    def handler(request):
        assert request.url.path == "/api/pull"
        return httpx.Response(200, stream=HeldChunks())

    install_model_server(monkeypatch, handler)
    worker = threading.Thread(
        target=lambda: first_response.append(api.post("/api/ollama/pull", json={"model": "tev1:0.8b-bf16"})),
        daemon=True,
    )
    worker.start()
    try:
        assert entered.wait(2)
        response = api.post("/api/ollama/pull", json={"model": "kev:4b-q4_K_M"})
        assert response.status_code == 409
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert first_response and json.loads(first_response[0].text.splitlines()[-1]).get("error")
    retry = api.post("/api/ollama/pull", json={"model": "tev1:0.8b-bf16"})
    assert retry.status_code == 200
    assert not main.app.state.ollama_pull_lock.locked()


def test_disconnect_before_pull_response_body_releases_the_slot(api, monkeypatch):
    def handler(request):
        if request.url.path == "/api/pull":
            return httpx.Response(200, stream=Chunks(b'{"status":"success"}\n'))
        return httpx.Response(200, json={"capabilities": ["decision"]})

    install_model_server(monkeypatch, handler)

    async def disconnect_before_body():
        response = await main.pull_ollama_model(main.PullModelRequest(model="tev1:0.8b-bf16"))
        assert main.app.state.ollama_pull_lock.locked()

        async def receive():
            return {"type": "http.disconnect"}

        async def disconnected_send(message):
            assert message["type"] == "http.response.start"
            raise OSError("Client disconnected before response body")

        with pytest.raises(ClientDisconnect):
            await response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, disconnected_send)
        assert not main.app.state.ollama_pull_lock.locked()

    asyncio.run(disconnect_before_body())
    retry = api.post("/api/ollama/pull", json={"model": "tev1:0.8b-bf16"})
    assert retry.status_code == 200
    assert json.loads(retry.text.splitlines()[-1]) == {"status": "success", "model": "tev1:0.8b-bf16"}


def test_review_uses_selected_model_snapshot_without_changing_default(api, monkeypatch):
    install_model_server(monkeypatch, installed_model_response)
    received_settings = []

    class Scorer:
        def __init__(self, settings):
            self.settings = settings
            self.id, self.name, self.model = settings.id, settings.name, settings.model

        async def check_connection(self):
            return {"status": "ok", "model": self.model}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def assess(self, **request):
            assert all(
                set(question["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
                for question in request["questions"].values()
            )
            return {
                "model": "mock-actual",
                "answers": {
                    key: {
                        "type": "choice",
                        "choice": "PASS",
                        "confidence": 1,
                        "probabilities": {status: int(status == "PASS") for status in MODEL_STATUSES},
                    }
                    for key in request["questions"]
                },
            }

    def make_client(settings):
        received_settings.append(settings)
        return Scorer(settings)

    monkeypatch.setattr(main, "create_provider", make_client)
    selection = {**upload_selection(api), "provider": "ollama", "model": "tev1:0.8b-bf16"}
    response = api.post("/api/reviews", json=selection)
    assert response.status_code == 202
    review_id = response.json()["id"]
    monkeypatch.setenv("OLLAMA_MODEL", "kev:9b-q8_0")
    for _ in range(100):
        review = api.get(f"/api/reviews/{review_id}").json()
        if review["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert review["status"] == "completed"
    assert review["model"] == "tev1:0.8b-bf16"
    assert received_settings and received_settings[0].model == "tev1:0.8b-bf16"
    assert get_settings("ollama").model == "kev:9b-q8_0"


def test_review_rejects_selected_nondecision_model_before_starting_a_job(api, monkeypatch):
    install_model_server(monkeypatch, installed_model_response)
    response = api.post(
        "/api/reviews", json={**upload_selection(api), "provider": "ollama", "model": "qwen3:1.7b"}
    )
    assert response.status_code == 400
    assert "decision" in response.json()["detail"].lower()
    assert not main.store.reviews


def test_jev_model_selection_is_supported_without_changing_server_default(api, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")
    default = get_settings("jev").model
    settings = main.selected_settings("jev", "jev-version-for-review")
    assert settings.model == "jev-version-for-review"
    assert get_settings("jev").model == default
    assert not main.store.reviews
