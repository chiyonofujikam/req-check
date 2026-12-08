"""Native Ollama decision API adapter for decision-capable models such as Kev."""

import asyncio
import json

import httpx

from ..api_calls import HTTP_HOOKS
from .base import ProviderError

MAX_QUESTIONS = 64
MAX_REQUEST_BYTES = 65536
RETRY_STATUSES = {408, 429}


class OllamaProvider:
    def __init__(self, settings, transport=None, max_retries=2):
        self.settings = settings
        self.id, self.name, self.model = settings.id, settings.name, settings.model
        self.transport = transport
        self.max_retries = max_retries
        self.client = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(timeout=self.settings.timeout, transport=self.transport, trust_env=False,
                                       event_hooks=HTTP_HOOKS)
        return self

    async def __aexit__(self, *args):
        if self.client is not None:
            await self.client.aclose()

    def _encode(self, state, questions):
        return json.dumps({"model": self.model, "state": state, "questions": questions},
                          ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")

    def _batches(self, state, questions):
        batch = {}
        for key, question in questions.items():
            candidate = {**batch, key: question}
            if len(candidate) > MAX_QUESTIONS or len(self._encode(state, candidate)) > MAX_REQUEST_BYTES:
                if not batch:
                    raise ProviderError("This requirement and rule exceed Ollama's decision input limit. Shorten the requirement or rule.")
                yield batch
                batch = {key: question}
                if len(self._encode(state, batch)) > MAX_REQUEST_BYTES:
                    raise ProviderError("This requirement and rule exceed Ollama's decision input limit. Shorten the requirement or rule.")
            else:
                batch = candidate
        if batch:
            yield batch

    def _http_error(self, status):
        if status == 404:
            return ProviderError("The Ollama model or decision endpoint was not found. Check OLLAMA_MODEL and use a recent Ollama version.", fatal=True)
        if status in {401, 403}:
            return ProviderError("The Ollama server denied the request. Check access to OLLAMA_BASE_URL.", fatal=True)
        if status == 413:
            return ProviderError("Ollama rejected the input size. Shorten the requirement or rule descriptions.")
        if status == 400:
            return ProviderError("Ollama rejected the decision request. Use a decision-capable model such as kev:4b-q4_K_M and check its context capacity.", fatal=True)
        if status == 429:
            return ProviderError("Ollama is busy after retries. Try again later.")
        return ProviderError("The Ollama decision request failed after retries. Check the local server and model.")

    async def _request(self, state, questions):
        base = self.settings.base_url
        endpoint = base + ("/systemone" if base.endswith("/v1") else "/v1/systemone")
        content = self._encode(state, questions)
        for attempt in range(self.max_retries + 1):
            try:
                response = await self.client.post(endpoint, content=content, headers={"Content-Type": "application/json"})
            except httpx.TimeoutException as exc:
                if attempt == self.max_retries:
                    raise ProviderError("Ollama timed out after retries. Increase OLLAMA_TIMEOUT_SECONDS or check the local model.") from exc
            except httpx.RequestError as exc:
                if attempt == self.max_retries:
                    raise ProviderError("Could not connect to Ollama. Start Ollama and check OLLAMA_BASE_URL.", fatal=True) from exc
            else:
                if response.is_success:
                    try:
                        body = response.json()
                        answers = body["answers"]
                    except (ValueError, KeyError, TypeError) as exc:
                        raise ProviderError("Ollama returned an invalid decision response. Try the review again.") from exc
                    if not isinstance(answers, dict) or set(answers) != set(questions):
                        raise ProviderError("Ollama returned incomplete or unexpected rule scores. Try the review again.")
                    if any(not isinstance(answer, dict) or answer.get("type") != "score" for answer in answers.values()):
                        raise ProviderError("Ollama returned an invalid score answer. Try the review again.")
                    return answers
                if (response.status_code not in RETRY_STATUSES and response.status_code < 500) or attempt == self.max_retries:
                    raise self._http_error(response.status_code)
            await asyncio.sleep(min(0.25 * 2 ** attempt, 2))

    async def assess(self, state, questions):
        if self.client is None:
            raise RuntimeError("The Ollama provider must be opened before use.")
        combined = {}
        for batch in self._batches(state, questions):
            combined.update(await self._request(state, batch))
        return combined
