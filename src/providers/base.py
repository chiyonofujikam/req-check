"""The small contract implemented by each decision/scoring service."""

from typing import Any, Protocol


class ProviderError(Exception):
    def __init__(self, message: str, *, fatal: bool = False):
        super().__init__(message)
        self.safe_message = message
        self.fatal = fatal


class DecisionProvider(Protocol):
    id: str
    name: str
    model: str

    async def __aenter__(self): ...
    async def __aexit__(self, exc_type, exc, traceback): ...
    async def assess(self, *, state: dict[str, Any], questions: dict[str, dict]) -> dict[str, Any]: ...
    async def check_connection(self) -> dict[str, Any]: ...
