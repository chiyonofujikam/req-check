"""Provider registry: add an adapter without changing review orchestration."""

from .base import DecisionProvider
from .base import ProviderError as ProviderError
from .jev import JevProvider
from .ollama import OllamaProvider

PROVIDERS = {"jev": JevProvider, "ollama": OllamaProvider}


def create_provider(settings) -> DecisionProvider:
    return PROVIDERS[settings.id](settings)
