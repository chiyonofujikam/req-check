"""Discover and download local Ollama decision models without shell commands."""

import asyncio
import json
import re

import httpx
from fastapi import HTTPException

MODEL_NAME = re.compile(
    r"(?:[A-Za-z0-9][A-Za-z0-9._-]*(?::[0-9]+)?/)*"
    r"[A-Za-z0-9][A-Za-z0-9._-]*(?::[A-Za-z0-9][A-Za-z0-9._-]*)?"
)


def validate_model_name(value):
    name = value.strip()
    if not name or len(name) > 256 or MODEL_NAME.fullmatch(name) is None:
        raise HTTPException(400, "Enter an Ollama model name and tag, such as kev:4b-q4_K_M.")
    if ":" not in name.rsplit("/", 1)[-1]:
        name += ":latest"
    tag = name.rsplit(":", 1)[-1].lower()
    if tag == "cloud" or tag.endswith("-cloud"):
        raise HTTPException(400, "Choose a local Ollama decision model. Cloud models are not supported here.")
    return name


class OllamaModelManager:
    def __init__(self, settings, transport=None):
        # Scoring also accepts a base ending in /v1; native management uses /api.
        self.base_url = settings.base_url.removesuffix("/v1")
        self.timeout = settings.timeout
        self.transport = transport
        self.client = None

    async def __aenter__(self):
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=10),
            transport=self.transport,
            trust_env=False,
        )
        return self

    async def __aexit__(self, *args):
        if self.client is not None:
            await self.client.aclose()

    def _http_error(self, status, *, model=False):
        if status == 404 and model:
            return HTTPException(404, "This Ollama model is not installed. Pull it before starting a review.")
        if status in {401, 403}:
            return HTTPException(503, "The Ollama server denied access. Check the configured Ollama server.")
        return HTTPException(
            503, "Ollama could not complete the model request. Check the server and model name."
        )

    async def _request(self, method, path, **kwargs):
        try:
            response = await self.client.request(method, self.base_url + path, **kwargs)
        except httpx.TimeoutException as exc:
            raise HTTPException(503, "Ollama timed out. Check the server and try again.") from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                503, "Could not connect to Ollama. Start Ollama and check OLLAMA_BASE_URL."
            ) from exc
        if not response.is_success:
            raise self._http_error(response.status_code, model=path == "/api/show")
        try:
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError
            return body
        except ValueError as exc:
            raise HTTPException(503, "Ollama returned an invalid model response. Try again.") from exc

    async def _show(self, name):
        body = await self._request("POST", "/api/show", json={"model": name})
        capabilities = body.get("capabilities", [])
        if not isinstance(capabilities, list) or any(not isinstance(item, str) for item in capabilities):
            raise HTTPException(
                503, "Ollama returned invalid model capabilities. Update Ollama and try again."
            )
        return body

    @staticmethod
    def _local_decision(body):
        return "decision" in body.get("capabilities", []) and not (
            body.get("remote_host") or body.get("remote_model")
        )

    async def validate_model(self, name):
        name = validate_model_name(name)
        body = await self._show(name)
        if not self._local_decision(body):
            raise HTTPException(
                400, "Choose an installed local model with Ollama's decision capability, such as Kev or Tev1."
            )
        return name

    async def list_models(self):
        body = await self._request("GET", "/api/tags")
        entries = body.get("models")
        if not isinstance(entries, list):
            raise HTTPException(503, "Ollama returned an invalid model list. Try again.")
        slots = asyncio.Semaphore(4)

        async def inspect(entry):
            if not isinstance(entry, dict):
                raise HTTPException(503, "Ollama returned an invalid model list. Try again.")
            name = entry.get("name") or entry.get("model")
            if not isinstance(name, str):
                raise HTTPException(503, "Ollama returned an invalid model list. Try again.")
            try:
                name = validate_model_name(name)
            except HTTPException:
                return None
            async with slots:
                try:
                    detail = await self._show(name)
                except HTTPException as exc:
                    if exc.status_code == 404:  # A model may be removed during refresh.
                        return None
                    raise
            if not self._local_decision(detail):
                return None
            size = entry.get("size", 0)
            return {
                "name": name,
                "size": size if isinstance(size, int) and size >= 0 else 0,
                "capabilities": detail["capabilities"],
            }

        models = await asyncio.gather(*(inspect(entry) for entry in entries))
        unique = {model["name"]: model for model in models if model is not None}
        return sorted(unique.values(), key=lambda model: model["name"].lower())

    async def pull_model(self, name):
        name = validate_model_name(name)
        try:
            async with self.client.stream(
                "POST", self.base_url + "/api/pull", json={"model": name, "stream": True}
            ) as response:
                if not response.is_success:
                    raise self._http_error(response.status_code)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        event = json.loads(line)
                    except ValueError as exc:
                        raise HTTPException(
                            502, "Ollama returned invalid download progress. Try pulling the model again."
                        ) from exc
                    if not isinstance(event, dict) or not isinstance(event.get("status", ""), str):
                        raise HTTPException(
                            502, "Ollama returned invalid download progress. Try pulling the model again."
                        )
                    if event.get("error"):
                        raise HTTPException(
                            502,
                            "Ollama could not pull this model. Check its exact name, available disk space, and the server connection.",
                        )
                    if event.get("status") == "success":
                        canonical = await self.validate_model(name)
                        yield {"status": "success", "model": canonical}
                        return
                    progress = {"status": event.get("status") or "Downloading model"}
                    for field in ("completed", "total"):
                        value = event.get(field)
                        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                            progress[field] = value
                    yield progress
            raise HTTPException(
                502, "The Ollama download ended before completion. Try pulling the model again."
            )
        except HTTPException as exc:
            yield {"error": exc.detail}
        except httpx.TimeoutException:
            yield {
                "error": "The Ollama download timed out. Check the server connection and retry to resume the download."
            }
        except httpx.RequestError:
            yield {
                "error": "The connection to Ollama was interrupted. Check the server and retry to resume the download."
            }
