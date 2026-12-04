"""Provider contracts, using local HTTP doubles instead of live model requests."""

import asyncio
from dataclasses import FrozenInstanceError
import json

import httpx
import pytest

from src import scoring
from src.providers.base import ProviderError
from src.providers.ollama import MAX_QUESTIONS, MAX_REQUEST_BYTES, OllamaProvider
from src.settings import ProviderConfigurationError, get_settings


def test_jev_adapter_uses_the_selected_settings_and_official_score_type(monkeypatch):
    from types import SimpleNamespace
    from src.providers import jev
    from typesafe_sdk import Score

    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")
    selected = get_settings("jev")
    calls = {}

    class SDKClient:
        def __init__(self, **kwargs):
            calls["constructor"] = kwargs
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            calls["closed"] = True
        async def system_one(self, **request):
            calls["request"] = request
            return SimpleNamespace(scores={"R0": SimpleNamespace(score=6.25, confidence=.8)})

    monkeypatch.setattr(jev, "AsyncTypeSafeClient", SDKClient)

    async def run():
        async with jev.JevProvider(selected) as provider:
            return await provider.assess({"requirement": "A test statement."}, questions(1))

    answer = asyncio.run(run())
    assert calls["constructor"]["api_key"] == "test-only-key"
    assert calls["constructor"]["model"] == selected.model
    assert isinstance(calls["request"]["questions"]["R0"], Score)
    assert answer["R0"] == {"type": "score", "score": 6.25, "confidence": .8}
    assert calls["closed"] is True


@pytest.fixture(autouse=True)
def clean_provider_environment(monkeypatch):
    for name in (
        "SCORING_PROVIDER", "TYPESAFE_API_KEY", "TYPESAFE_DEFAULT_MODEL", "TYPESAFE_BASE_URL",
        "OLLAMA_MODEL", "OLLAMA_BASE_URL", "OLLAMA_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def questions(count, description="Use active voice."):
    return {
        f"R{index}": {
            "type": "score",
            "instructions": {"rule": description},
            "criteria": [f"Quality level {level}" for level in range(1, 11)],
        }
        for index in range(count)
    }


def response_for(request, score=7.5):
    payload = json.loads(request.content)
    return httpx.Response(200, json={
        "model": payload["model"],
        "answers": {key: {"type": "score", "score": score, "confidence": .9} for key in payload["questions"]},
    })


def test_default_jev_and_local_settings_do_not_share_credentials(monkeypatch):
    assert get_settings().id == "jev"
    assert get_settings().configured is False
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-secret")
    assert get_settings("jev").configured is True
    local = get_settings("ollama")
    assert local.id == "ollama"
    assert local.model == "kev:4b-q4_K_M"
    assert local.configured is True
    assert "test-only-secret" not in repr(local)


def test_env_selection_model_trimming_and_immutable_snapshot(monkeypatch):
    monkeypatch.setenv("SCORING_PROVIDER", " OLLAMA ")
    monkeypatch.setenv("OLLAMA_MODEL", " kev:4b-q4_K_M ")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/")
    selected = get_settings()
    assert selected.id == "ollama"
    assert selected.model == "kev:4b-q4_K_M"
    assert selected.base_url == "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_MODEL", "another-model")
    assert selected.model == "kev:4b-q4_K_M"
    assert get_settings().model == "another-model"
    with pytest.raises((FrozenInstanceError, AttributeError)):
        selected.model = "mutated"


@pytest.mark.parametrize("name,value", [
    ("SCORING_PROVIDER", "unknown-provider"),
    ("OLLAMA_BASE_URL", "ftp://localhost:11434"),
    ("OLLAMA_BASE_URL", "http://user:secret@localhost:11434"),
    ("OLLAMA_TIMEOUT_SECONDS", "-1"),
    ("OLLAMA_TIMEOUT_SECONDS", "nan"),
    ("OLLAMA_TIMEOUT_SECONDS", "not-a-number"),
])
def test_invalid_provider_configuration_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ProviderConfigurationError):
        get_settings() if name == "SCORING_PROVIDER" else get_settings("ollama")


def test_ollama_uses_native_decision_api_and_preserves_native_scores(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-secret")
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == "POST"
        assert request.url.path == "/v1/systemone"
        assert "authorization" not in request.headers
        payload = json.loads(request.content)
        assert payload["model"] == "kev:4b-q4_K_M"
        assert payload["state"] == {"requirement": "The screen shall display the time."}
        assert set(payload) <= {"model", "state", "questions", "keep_alive"}
        assert payload["questions"]["R0"]["type"] == "score"
        assert len(payload["questions"]["R0"]["criteria"]) == 10
        assert b"test-only-secret" not in request.content
        return response_for(request)

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            result = await provider.assess({"requirement": "The screen shall display the time."}, questions(1))
            assert result["R0"]["score"] == 7.5
            assert result["R0"]["confidence"] == .9

    asyncio.run(run())
    assert len(calls) == 1


def test_ollama_chunks_question_count_without_losing_rules():
    requested = []

    def handler(request):
        payload = json.loads(request.content)
        assert 1 <= len(payload["questions"]) <= MAX_QUESTIONS
        assert len(request.content) <= MAX_REQUEST_BYTES
        requested.extend(payload["questions"])
        return response_for(request)

    expected = questions(MAX_QUESTIONS + 1)

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            result = await provider.assess({"requirement": "A test statement."}, expected)
            assert set(result) == set(expected)

    asyncio.run(run())
    assert len(requested) == len(set(requested)) == len(expected)


def test_ollama_chunks_actual_utf8_bytes_instead_of_character_count():
    sizes = []

    def handler(request):
        sizes.append(len(request.content))
        assert len(request.content) <= MAX_REQUEST_BYTES
        return response_for(request)

    expected = questions(20, "é" * 3000)

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            assert set(await provider.assess({"requirement": "Test."}, expected)) == set(expected)

    asyncio.run(run())
    assert len(sizes) > 1


def test_oversized_single_question_is_rejected_without_a_network_request():
    def handler(request):
        pytest.fail("An oversized question must not be submitted.")

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            with pytest.raises(ProviderError):
                await provider.assess({"requirement": "Test."}, questions(1, "é" * MAX_REQUEST_BYTES))

    asyncio.run(run())


@pytest.mark.parametrize("status", [400, 404, 413])
def test_local_http_errors_are_safe_and_not_retried(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": "SECRET credentials and private requirement text"})

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            with pytest.raises(ProviderError) as error:
                await provider.assess({"requirement": "Test."}, questions(1))
            assert "SECRET" not in str(error.value)
            assert "private requirement" not in str(error.value)
            assert "Ollama" in str(error.value)

    asyncio.run(run())
    assert len(calls) == 1


def test_transient_local_failure_is_retried_with_a_bound():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) == 1 else response_for(request)

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler), max_retries=1) as provider:
            result = await provider.assess({"requirement": "Test."}, questions(1))
            assert result["R0"]["score"] == 7.5

    asyncio.run(run())
    assert len(calls) == 2


def test_cancelling_local_request_propagates_cancellation():
    async def run():
        entered = asyncio.Event()

        async def handler(request):
            entered.set()
            await asyncio.Event().wait()

        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            task = asyncio.create_task(provider.assess({"requirement": "Test."}, questions(1)))
            await asyncio.wait_for(entered.wait(), timeout=1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())


class RecordedProvider:
    id = "ollama"
    name = "Ollama"
    model = "kev:4b-q4_K_M"

    def __init__(self, answers):
        self.answers = answers

    async def assess(self, state, questions):
        return self.answers


def test_common_scoring_normalizes_both_providers_with_the_same_weights():
    rules = [{"id": "R1", "description": "Rule one", "weight": 0},
             {"id": "R2", "description": "Rule two", "weight": 10}]
    provider = RecordedProvider({"R1": {"type": "score", "score": 0, "confidence": .8},
                                 "R2": {"type": "score", "score": 8.25, "confidence": .95}})
    result = asyncio.run(scoring.score_requirement(provider, {"id": "REQ", "text": "A test statement."}, rules))
    assert result["score"] == 9.25
    assert [rule["score"] for rule in result["rules"]] == [1, 9.25]
    assert result["rules"][1]["confidence"] == .95


@pytest.mark.parametrize("answers", [
    {},
    {"R1": {"type": "score", "score": 1, "confidence": .9}, "EXTRA": {"type": "score", "score": 2, "confidence": .9}},
    {"R1": {"type": "score", "score": True, "confidence": .9}},
    {"R1": {"type": "score", "score": "7", "confidence": .9}},
    {"R1": {"type": "score", "score": float("nan"), "confidence": .9}},
    {"R1": {"type": "score", "score": 10, "confidence": .9}},
    {"R1": {"type": "score", "score": 7, "confidence": float("inf")}},
    {"R1": {"type": "score", "score": 7, "confidence": True}},
])
def test_common_scoring_rejects_missing_extra_or_invalid_native_scores(answers):
    with pytest.raises(scoring.ScoringError):
        asyncio.run(scoring.score_requirement(RecordedProvider(answers), {"text": "Test."},
                                            [{"id": "R1", "description": "Rule", "weight": 1}]))
