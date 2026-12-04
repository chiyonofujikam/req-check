"""Adapter for the official TypeSafe SDK."""

from typesafe_sdk import AsyncTypeSafeClient, RetryPolicy, Score


class JevProvider:
    def __init__(self, settings):
        self.settings = settings
        self.id, self.name, self.model = settings.id, settings.name, settings.model
        self.client = None

    async def __aenter__(self):
        self.client = AsyncTypeSafeClient(
            model=self.model, api_key=self.settings.api_key, base_url=self.settings.base_url,
            timeout=self.settings.timeout, retry=RetryPolicy(max_retries=2, timeout=90.0),
        )
        await self.client.__aenter__()
        return self

    async def __aexit__(self, *args):
        if self.client is not None:
            await self.client.__aexit__(*args)

    async def assess(self, state, questions):
        response = await self.client.system_one(
            state=state,
            questions={key: Score(instructions=question["instructions"], criteria=question["criteria"])
                       for key, question in questions.items()},
        )
        return {key: {"type": "score", "score": answer.score, "confidence": answer.confidence}
                for key, answer in response.scores.items()}
