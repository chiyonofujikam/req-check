"""Native decision contracts using HTTP doubles, never a live model."""

import asyncio
import json
from dataclasses import FrozenInstanceError, replace

import httpx
import pytest

from src import scoring
from src.decisions import MODEL_STATUSES
from src.providers.base import ProviderError
from src.providers.jev import JevProvider
from src.providers.ollama import OllamaProvider
from src.settings import ProviderConfigurationError, get_settings
from src.tests.rule_fixtures import CANONICAL


@pytest.fixture(autouse=True)
def clean_provider_environment(monkeypatch):
    for name in (
        "SCORING_PROVIDER",
        "TYPESAFE_API_KEY",
        "TYPESAFE_DEFAULT_MODEL",
        "TYPESAFE_BASE_URL",
        "OLLAMA_MODEL",
        "OLLAMA_BASE_URL",
        "OLLAMA_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def questions(count, description="Is the subject responsible for the action?"):
    return {
        f"R{index}": {
            "type": "choice",
            "criteria": {status: description if status == "PASS" else status for status in MODEL_STATUSES},
        }
        for index in range(count)
    }


def choice(status="PASS"):
    return {
        "type": "choice",
        "choice": status,
        "confidence": 0.9,
        "probabilities": {value: 1.0 if value == status else 0.0 for value in MODEL_STATUSES},
    }


def response_for(request, status="PASS", model="resolved-decision-model"):
    payload = json.loads(request.content)
    return httpx.Response(
        200, json={"model": model, "answers": {key: choice(status) for key in payload["questions"]}}
    )


def test_default_jev_and_local_settings_do_not_share_credentials(monkeypatch):
    assert get_settings().id == "jev"
    assert get_settings().configured is False
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-secret")
    assert get_settings("jev").configured is True
    local = get_settings("ollama")
    assert local.id == "ollama"
    assert local.model == "nimble"
    assert local.configured is True
    assert local.api_key == ""
    assert "test-only-secret" not in repr(local)
    assert "test-only-secret" not in json.dumps(get_settings("jev").public())


def test_env_selection_model_trimming_and_immutable_snapshot(monkeypatch):
    monkeypatch.setenv("SCORING_PROVIDER", " OLLAMA ")
    monkeypatch.setenv("OLLAMA_MODEL", " nimble:latest ")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/")
    selected = get_settings()
    assert selected.id == "ollama"
    assert selected.model == "nimble:latest"
    assert selected.base_url == "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_MODEL", "another-model")
    assert selected.model == "nimble:latest"
    assert get_settings().model == "another-model"
    with pytest.raises((FrozenInstanceError, AttributeError)):
        selected.model = "mutated"


@pytest.mark.parametrize(
    "name,value",
    [
        ("SCORING_PROVIDER", "unknown-provider"),
        ("OLLAMA_BASE_URL", "ftp://localhost:11434"),
        ("OLLAMA_BASE_URL", "http://user:secret@localhost:11434"),
        ("OLLAMA_BASE_URL", "http://localhost:invalid"),
        ("OLLAMA_TIMEOUT_SECONDS", "-1"),
        ("OLLAMA_TIMEOUT_SECONDS", "nan"),
        ("OLLAMA_TIMEOUT_SECONDS", "not-a-number"),
    ],
)
def test_invalid_provider_configuration_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ProviderConfigurationError):
        get_settings() if name == "SCORING_PROVIDER" else get_settings("ollama")


@pytest.mark.parametrize("provider_class,provider_id", [(JevProvider, "jev"), (OllamaProvider, "ollama")])
def test_adapters_send_native_choice_schema_and_preserve_response(monkeypatch, provider_class, provider_id):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-secret")
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == "POST"
        assert request.url.path == "/v1/systemone"
        if provider_id == "jev":
            assert request.headers["authorization"] == "Bearer test-only-secret"
            assert request.url.host == "api.typesafe.ai"
        else:
            assert "authorization" not in request.headers
        payload = json.loads(request.content)
        assert set(payload) == {"model", "state", "questions"}
        assert payload["state"] == {"requirement": "The screen shall display the time."}
        assert payload["questions"]["R0"]["type"] == "choice"
        assert set(payload["questions"]["R0"]) == {"type", "criteria"}
        assert set(payload["questions"]["R0"]["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
        assert "weight" not in payload["questions"]["R0"]
        assert b"test-only-secret" not in request.content
        return response_for(request)

    async def run():
        async with provider_class(
            get_settings(provider_id), transport=httpx.MockTransport(handler)
        ) as provider:
            result = await provider.assess(
                {"requirement": "The screen shall display the time."}, questions(1)
            )
            assert result["model"] == "resolved-decision-model"
            assert result["answers"]["R0"] == choice()

    asyncio.run(run())
    assert len(calls) == 1


def test_equivalent_adapter_responses_normalize_identically_in_shared_engine(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-only-key")
    requirement = {
        "id": "REQ-1",
        "text": "The display shall show the current time.",
        "sheet": "Requirements",
        "row": 2,
    }
    rules = [
        {key: CANONICAL[rule_id][key] for key in ("id", "description", "weight")} for rule_id in ("R1", "R2")
    ]

    def handler(request):
        payload = json.loads(request.content)
        for question in payload["questions"].values():
            assert set(question) == {"type", "criteria"}
            assert set(question["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
        return httpx.Response(
            200,
            json={
                "model": "resolved-model",
                "answers": {key: choice("FAIL" if key == "R2" else "PASS") for key in payload["questions"]},
            },
        )

    async def run():
        results = []
        for provider_class, provider_id in ((JevProvider, "jev"), (OllamaProvider, "ollama")):
            async with provider_class(
                get_settings(provider_id), transport=httpx.MockTransport(handler)
            ) as provider:
                results.append(
                    await scoring.EvaluationEngine([requirement], rules).evaluate(provider, requirement)
                )
        return results

    left, right = asyncio.run(run())
    fields = (
        "rule_id",
        "status",
        "raw_model_status",
        "original_weight",
        "effective_weight",
        "applied_penalty",
        "probabilities",
        "confidence",
    )
    assert [{key: row[key] for key in fields} for row in left["rules"]] == [
        {key: row[key] for key in fields} for row in right["rules"]
    ]
    assert left["confirmed_penalty"] == right["confirmed_penalty"] == CANONICAL["R2"]["weight"]
    assert left["unresolved_count"] == right["unresolved_count"] == 0
    assert {row["provider"] for row in left["rules"]} == {"jev"}
    assert {row["provider"] for row in right["rules"]} == {"ollama"}


def test_ollama_connection_tests_version_capability_digest_and_real_decision():
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.35.1"})
        if request.url.path == "/api/show":
            assert json.loads(request.content) == {"model": "nimble"}
            return httpx.Response(200, json={"capabilities": ["decision"]})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "nimble:latest", "digest": "sha256:fixture"}]}
            )
        assert request.url.path == "/v1/systemone"
        payload = json.loads(request.content)
        assert payload["questions"]["smoke"]["type"] == "choice"
        assert set(payload["questions"]["smoke"]) == {"type", "criteria"}
        assert set(payload["questions"]["smoke"]["criteria"]) == {"PASS", "FAIL", "NOT_APPLICABLE"}
        assert payload["state"] == {"test": "READY"}
        return response_for(request, model="nimble:latest")

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            result = await provider.check_connection()
            assert result["ok"] is True
            assert result["model"] == "nimble:latest"
            assert provider.resolved_model == "nimble:latest"
            assert provider.model_digest == "sha256:fixture"

    asyncio.run(run())
    assert calls == [
        ("GET", "/api/version"),
        ("POST", "/api/show"),
        ("GET", "/api/tags"),
        ("POST", "/v1/systemone"),
    ]


@pytest.mark.parametrize("version", ["0.34.9", "0.1.0", "invalid", ""])
def test_unsupported_ollama_version_prevents_model_request(version):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json={"version": version})

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            with pytest.raises(ProviderError, match="0.35.0"):
                await provider.check_connection()

    asyncio.run(run())
    assert calls == ["/api/version"]


@pytest.mark.parametrize(
    "detail",
    [
        {"capabilities": ["completion"]},
        {"capabilities": ["decision"], "remote_host": "cloud.example"},
        {"capabilities": ["decision"], "remote_model": "remote-model"},
    ],
)
def test_incompatible_or_remote_model_has_no_endpoint_fallback(detail):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(
            200, json={"version": "0.35.0"} if request.url.path == "/api/version" else detail
        )

    async def run():
        async with OllamaProvider(get_settings("ollama"), transport=httpx.MockTransport(handler)) as provider:
            with pytest.raises(ProviderError, match="local decision-capable"):
                await provider.check_connection()

    asyncio.run(run())
    assert calls == ["/api/version", "/api/show"]


def test_shared_planner_splits_question_count_without_missing_or_duplicate_checks():
    settings = replace(get_settings("ollama"), max_questions=4, max_context_bytes=65536)
    expected = questions(11)
    batches = scoring.split_requests(settings.model, {"requirement": "A test statement."}, expected, settings)
    requested = [key for batch in batches for key in batch["questions"]]
    assert len(batches) == 3
    assert len(requested) == len(set(requested)) == len(expected)
    assert set(requested) == set(expected)
    assert all(len(batch["questions"]) <= 4 for batch in batches)


def test_shared_planner_uses_utf8_byte_budget_and_rejects_oversized_indivisible_input():
    settings = replace(get_settings("ollama"), max_request_bytes=8000, max_context_bytes=8000)
    expected = questions(8, "\u00e9" * 1500)
    batches = scoring.split_requests(settings.model, {"requirement": "Test."}, expected, settings)
    assert len(batches) > 1
    assert all(len(scoring.canonical(batch).encode("utf-8")) <= 8000 for batch in batches)
    assert sum(len(batch["questions"]) for batch in batches) == len(expected)
    with pytest.raises(scoring.ScoringError, match="exceeds"):
        scoring.split_requests(
            settings.model, {"requirement": "Test."}, questions(1, "\u00e9" * 8000), settings
        )


@pytest.mark.parametrize("status", [400, 404, 413])
def test_http_errors_are_safe_and_not_retried(status):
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


@pytest.mark.parametrize("recover", [True, False])
def test_transient_failures_are_retried_with_a_bound(recover):
    calls = []

    def handler(request):
        calls.append(request)
        return response_for(request) if recover and len(calls) == 2 else httpx.Response(503)

    async def run():
        async with OllamaProvider(
            get_settings("ollama"), transport=httpx.MockTransport(handler), max_retries=1
        ) as provider:
            if recover:
                assert (await provider.assess({"requirement": "Test."}, questions(1)))["answers"]["R0"][
                    "choice"
                ] == "PASS"
            else:
                with pytest.raises(ProviderError, match="HTTP 503"):
                    await provider.assess({"requirement": "Test."}, questions(1))

    asyncio.run(run())
    assert len(calls) == 2


@pytest.mark.parametrize("exception", [httpx.ReadTimeout, httpx.ConnectError])
def test_timeout_and_connection_errors_retry_then_remain_technical(exception):
    calls = []

    def handler(request):
        calls.append(request)
        raise exception("SECRET", request=request)

    async def run():
        async with OllamaProvider(
            get_settings("ollama"), transport=httpx.MockTransport(handler), max_retries=1
        ) as provider:
            with pytest.raises(ProviderError, match="after 2 attempts") as error:
                await provider.assess({"requirement": "Test."}, questions(1))
            assert "SECRET" not in str(error.value)

    asyncio.run(run())
    assert len(calls) == 2


def test_cancelling_request_propagates_cancellation():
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
