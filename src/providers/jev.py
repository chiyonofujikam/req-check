"""Adapter for the official TypeSafe SDK."""

from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy, Score
import httpx2

from ..api_calls import HTTP_HOOKS


class JevProvider:
    def __init__(self, settings):
        self.settings = settings
        self.id, self.name, self.model = settings.id, settings.name, settings.model
        self.client = None
        self.http_client = None

    async def __aenter__(self):
        self.http_client = httpx2.AsyncClient(timeout=self.settings.timeout, event_hooks=HTTP_HOOKS)
        self.client = AsyncTypeSafeClient(
            model=self.model, api_key=self.settings.api_key, base_url=self.settings.base_url,
            timeout=self.settings.timeout, retry=RetryPolicy(max_retries=2, timeout=90.0),
            http_client=self.http_client, compression=False,
        )
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *args):
        try:
            if self.client is not None:
                await self.client.__aexit__(*args)
        finally:
            if self.http_client is not None:
                await self.http_client.aclose()

    async def assess(self, state, questions):
        response = await self.client.system_one(
            state=state,
            questions={key: Score(instructions=question["instructions"], criteria=question["criteria"])
                       for key, question in questions.items()},
        )
        return {key: {"type": "score", "score": answer.score, "confidence": answer.confidence}
                for key, answer in response.scores.items()}
