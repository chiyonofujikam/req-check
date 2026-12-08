import asyncio
import json
import time

from fastapi.testclient import TestClient
import httpx
import httpx2
import pytest

from src import main
from src.api_calls import CallLog, MAX_BODY
from src.providers.ollama import OllamaProvider
from src.providers import jev
from src.settings import get_settings


def test_ollama_records_actual_request_and_raw_response_for_each_retry(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "kev:4b-q4_K_M")
    log = CallLog("private-key")
    native = {"answers": {"R1": {"type": "score", "score": 7.25, "confidence": .9}}, "usage": {"input_tokens": 99}}
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(503, json={"error": "private-key"}) if len(sent) == 1 else httpx.Response(200, json=native)

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler), max_retries=1) as provider:
            with log.bind({"id": "REQ-1", "row": 3, "sheet": "Requirements"}):
                await provider.assess({"requirement": "The screen shall show time."}, {"R1": {"type": "score", "criteria": ["Poor", "Good"]}})
    asyncio.run(run())
    assert len(log.calls) == 2
    assert log.calls[0]["status_code"] == 503
    assert log.calls[0]["response"] == {"error": "[redacted]"}
    assert log.calls[1]["request"] == sent[1]
    assert log.calls[1]["response"] == native
    assert log.calls[1]["row"] == 3
    assert log.calls[1]["duration_ms"] >= 0
    assert "request" not in log.summaries()["calls"][0]


def test_connection_failure_keeps_request_with_interrupted_status():
    log = CallLog()
    def handler(request):
        raise httpx.ConnectError("SECRET", request=request)
    async def run():
        from src.api_calls import HTTP_HOOKS
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), event_hooks=HTTP_HOOKS) as client:
            with pytest.raises(httpx.ConnectError), log.bind({"id": "REQ"}):
                await client.post("http://local/api", json={"model": "kev"})
    asyncio.run(run())
    assert log.calls[0]["request"] == {"model": "kev"}
    assert log.calls[0]["status"] == "interrupted"
    assert "SECRET" not in json.dumps(log.calls)


def test_jev_sdk_http_calls_are_captured_without_authorization(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    log = CallLog("private-key")
    original = httpx2.AsyncClient
    def handler(request):
        assert request.headers.get("authorization")
        return httpx2.Response(401, json={"error": "private-key"})
    monkeypatch.setattr(jev.httpx2, "AsyncClient", lambda **kwargs: original(**kwargs, transport=httpx2.MockTransport(handler)))
    async def run():
        async with jev.JevProvider(get_settings("jev")) as provider:
            with pytest.raises(Exception), log.bind({"id": "REQ-2"}):
                await provider.assess({"requirement": "Test"}, {"R1": {"instructions": "Rate this", "criteria": ["Poor", "Good"]}})
    asyncio.run(run())
    assert log.calls and log.calls[0]["status_code"] == 401
    assert log.calls[0]["request"]["state"] == {"requirement": "Test"}
    assert "private-key" not in json.dumps(log.calls)


def test_trace_redaction_and_large_body_limits():
    log = CallLog("secret")
    assert log.body(b'{"api_key":"secret", "nested":{"password":"anything"}}') == {"api_key": "[redacted]", "nested": {"password": "[redacted]"}}
    assert log.body(json.dumps({"data": "x" * MAX_BODY}).encode())["truncated"] is True


def test_call_endpoints_keep_bodies_out_of_summary_and_expire_with_review(monkeypatch):
    monkeypatch.setattr(main, "store", main.Store())
    main.store.reviews["review"] = (time.monotonic(), {"status": "completed"})
    log = CallLog()
    log.calls.append({"id": 1, "request": {"model": "kev"}, "response": {"answers": {}}, "status": "completed"})
    main.store.call_logs["review"] = log
    with TestClient(main.app) as client:
        assert "request" not in client.get("/api/reviews/review/calls").json()["calls"][0]
        assert client.get("/api/reviews/review/calls/1").json()["request"] == {"model": "kev"}
        assert client.get("/api/reviews/review/calls/2").status_code == 404
        main.store.reviews["review"] = (time.monotonic() - main.TTL_SECONDS - 1, {"status": "completed"})
        assert client.get("/api/reviews/review/calls").status_code == 404
        assert "review" not in main.store.call_logs
