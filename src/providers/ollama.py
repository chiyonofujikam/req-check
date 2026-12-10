"""Ollama native decisions; no chat or cloud fallback."""

import re

from .base import ProviderError
from .native import NativeProvider


class OllamaProvider(NativeProvider):
    async def check_connection(self):
        root = self.settings.base_url.removesuffix("/v1")
        version = await self.get_json("GET", root + "/api/version")
        match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", str(version.get("version", "")))
        if not match or tuple(map(int, match.groups())) < (0, 35, 0):
            raise ProviderError("Ollama 0.35.0 or later is required. Update Ollama and restart the server.")
        detail = await self.get_json("POST", root + "/api/show", json={"model": self.model})
        if (
            "decision" not in detail.get("capabilities", [])
            or detail.get("remote_host")
            or detail.get("remote_model")
        ):
            raise ProviderError(
                "Install a local decision-capable model such as nimble; the selected model is incompatible."
            )
        tags = await self.get_json("GET", root + "/api/tags")
        selected = self.model if ":" in self.model else self.model + ":latest"
        self.model_digest = next(
            (
                m.get("digest")
                for m in tags.get("models", [])
                if m.get("name", m.get("model")) in {self.model, selected}
            ),
            None,
        )
        smoke = await super().check_connection()
        return {**smoke, "version": version["version"], "capabilities": detail["capabilities"]}
