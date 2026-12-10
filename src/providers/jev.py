"""Jev native System One adapter. Credentials never enter request state."""

from .native import NativeProvider


class JevProvider(NativeProvider):
    def headers(self):
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self.settings.api_key}"}
