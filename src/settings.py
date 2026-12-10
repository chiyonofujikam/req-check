"""Validated, immutable scoring settings. Secrets never enter API metadata."""

import math
import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit

PROVIDER_NAMES = {"jev": "TypeSafe Jev", "ollama": "Ollama"}


class ProviderConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class ProviderSettings:
    id: str
    name: str
    model: str
    base_url: str
    api_key: str = field(repr=False)
    timeout: float = 30.0
    concurrency: int = 3
    max_questions: int = 64
    max_request_bytes: int = 65536
    # Configurable conservative payload heuristic, not an exact tokenizer count.
    max_context_bytes: int = 28000

    @property
    def configured(self):
        return self.id == "ollama" or self.api_key not in {"", "*", "your-api-key", "your_api_key_here"}

    @property
    def setup_message(self):
        return (
            None
            if self.configured
            else "Add TYPESAFE_API_KEY to .env and restart the app to enable TypeSafe Jev."
        )

    def public(self):
        return {
            "id": self.id,
            "name": self.name,
            "model": self.model,
            "configured": self.configured,
            "base_url": self.base_url,
            "timeout": self.timeout,
        }


def _base_url(name, default):
    value = os.getenv(name, default).strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and not parsed.query
            and not parsed.fragment
        )
        _ = parsed.port  # Access validates the port and can raise ValueError.
    except ValueError:
        valid = False
    if not valid:
        raise ProviderConfigurationError(
            f"Set {name} to a valid HTTP or HTTPS server URL without credentials."
        )
    return value


def _timeout():
    try:
        value = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "180"))
    except ValueError as exc:
        raise ProviderConfigurationError(
            "OLLAMA_TIMEOUT_SECONDS must be a number between 1 and 900."
        ) from exc
    if not math.isfinite(value) or not 1 <= value <= 900:
        raise ProviderConfigurationError("OLLAMA_TIMEOUT_SECONDS must be a number between 1 and 900.")
    return value


def get_settings(provider_id=None):
    selected = (
        (provider_id if provider_id is not None else os.getenv("SCORING_PROVIDER", "jev")).strip().lower()
    )
    if selected not in PROVIDER_NAMES:
        raise ProviderConfigurationError("SCORING_PROVIDER must be either 'jev' or 'ollama'.")
    if selected == "jev":
        return ProviderSettings(
            id=selected,
            name=PROVIDER_NAMES[selected],
            model=os.getenv("TYPESAFE_DEFAULT_MODEL", "jev-latest").strip() or "jev-latest",
            base_url=_base_url("TYPESAFE_BASE_URL", "https://api.typesafe.ai"),
            api_key=os.getenv("TYPESAFE_API_KEY", "").strip(),
        )
    model = os.getenv("OLLAMA_MODEL", "nimble").strip()
    if not model:
        raise ProviderConfigurationError("Set OLLAMA_MODEL to an installed Ollama decision model.")
    return ProviderSettings(
        id=selected,
        name=PROVIDER_NAMES[selected],
        model=model,
        base_url=_base_url("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        api_key="",
        timeout=_timeout(),
        concurrency=1,
    )
