"""HTTP plumbing only. Normalization, policies and penalties live in scoring."""

import asyncio

import httpx

from ..api_calls import HTTP_HOOKS
from ..decisions import normalize_answer
from .base import ProviderError


class NativeProvider:
    def __init__(self, settings, transport=None, max_retries=2):
        self.settings = settings
        self.id, self.name, self.model = settings.id, settings.name, settings.model
        self.transport, self.max_retries = transport, max_retries
        self.client = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            timeout=self.settings.timeout, transport=self.transport, trust_env=False, event_hooks=HTTP_HOOKS
        )
        return self

    async def __aexit__(self, *args):
        if self.client:
            await self.client.aclose()

    def headers(self):
        return {"Content-Type": "application/json"}

    @property
    def endpoint(self):
        base = self.settings.base_url.rstrip("/")
        return base + ("/systemone" if base.endswith("/v1") else "/v1/systemone")

    async def get_json(self, method, url, **kwargs):
        if self.client is None:
            raise RuntimeError("Open the provider with async with before making requests.")
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.request(method, url, headers=self.headers(), **kwargs)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                if attempt == self.max_retries:
                    category = "timeout" if isinstance(exc, httpx.TimeoutException) else "connection_error"
                    raise ProviderError(
                        f"{self.name}: {category} after {attempt + 1} attempts. Check server availability and timeout settings."
                    ) from exc
            else:
                if response.is_success:
                    try:
                        body = response.json()
                        if not isinstance(body, dict):
                            raise ValueError("Expected an object")
                        return body
                    except ValueError as exc:
                        raise ProviderError(
                            f"{self.name}: invalid JSON response from native decision API."
                        ) from exc
                transient = response.status_code in {408, 429} or response.status_code >= 500
                if not transient or attempt == self.max_retries:
                    hint = (
                        " Verify the model and native decision endpoint; update the server if unsupported."
                        if response.status_code in {400, 404}
                        else ""
                    )
                    raise ProviderError(
                        f"{self.name}: HTTP {response.status_code} from native API.{hint}",
                        fatal=response.status_code in {401, 403},
                    )
            await asyncio.sleep(min(0.25 * 2**attempt, 2))

    async def assess(self, state, questions):
        return await self.get_json(
            "POST", self.endpoint, json={"model": self.model, "state": state, "questions": questions}
        )

    async def check_connection(self):
        questions = {
            "smoke": {
                "type": "choice",
                "criteria": {
                    "PASS": "The supplied state.test text contains the exact word READY.",
                    "FAIL": "The supplied state.test text is present and readable but does not contain the exact word READY.",
                    "NOT_APPLICABLE": "The state has no test field to assess.",
                    "UNKNOWN": "The test field exists but its content cannot be read or assessed reliably.",
                },
            }
        }
        body = await self.assess({"test": "READY"}, questions)
        if not isinstance(body.get("model"), str) or not body["model"].strip():
            raise ProviderError("Native smoke test response omitted the actual model identifier.")
        answer = normalize_answer(
            body.get("answers", {}).get("smoke"), {"min_confidence": 0, "min_probability": 0}
        )
        if answer.get("technical_error") or answer.get("raw_model_status") != "PASS":
            raise ProviderError(
                "Native choice smoke test failed. Verify the decision model and server version."
            )
        self.resolved_model = body["model"]
        return {
            "ok": True,
            "provider": self.id,
            "model": body["model"],
            "endpoint": self.endpoint,
            "decision": answer,
        }
