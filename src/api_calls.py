"""Bounded, in-memory HTTP traces for the review inspector."""

import json
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

CURRENT_CALLS = ContextVar("review_api_calls", default=None)
MAX_BYTES = 8 * 1024 * 1024
MAX_CALLS = 500
MAX_BODY = 256 * 1024
SECRET_FIELDS = {"authorization", "api_key", "apikey", "access_token", "refresh_token", "password"}


class CallLog:
    def __init__(self, secret=""):
        self.calls = []
        self.omitted = 0
        self.size = 0
        self.secrets = [
            value for value in (secret if isinstance(secret, (list, tuple)) else [secret]) if value
        ]

    def redact(self, value):
        if isinstance(value, dict):
            return {
                key: "[redacted]" if key.lower() in SECRET_FIELDS else self.redact(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[redacted]")
            return value
        return value

    def body(self, content):
        text = content.decode("utf-8", errors="replace")
        try:
            value = self.redact(json.loads(text))
        except ValueError:
            value = self.redact(text)
        encoded = json.dumps(value, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > MAX_BODY:
            value = {
                "truncated": True,
                "preview": encoded.encode("utf-8")[:MAX_BODY].decode("utf-8", errors="ignore"),
            }
        return value

    @contextmanager
    def bind(self, requirement):
        records = []
        token = CURRENT_CALLS.set((self, requirement, records))
        try:
            yield
        finally:
            for record in records:
                if record["status"] == "pending":
                    record.update(
                        status="interrupted",
                        error="No HTTP response was received (connection failure, timeout, or cancellation).",
                        duration_ms=round((time.monotonic() - record.pop("_started")) * 1000),
                    )
            CURRENT_CALLS.reset(token)

    def summaries(self):
        return {
            "calls": [
                {
                    key: value
                    for key, value in record.items()
                    if key not in {"request", "response", "_started"}
                }
                for record in self.calls
            ],
            "omitted": self.omitted,
        }


async def capture_request(request):
    context = CURRENT_CALLS.get()
    if context is None:
        return
    log, requirement, records = context
    body = log.body(await request.aread())
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    if len(log.calls) >= MAX_CALLS or log.size + size + MAX_BODY > MAX_BYTES:
        log.omitted += 1
        return
    url = urlsplit(str(request.url))
    record = {
        "id": len(log.calls) + 1,
        "requirement_id": requirement.get("id", ""),
        "row": requirement.get("row"),
        "sheet": requirement.get("sheet", ""),
        "method": request.method,
        "endpoint": urlunsplit((url.scheme, url.netloc.rsplit("@", 1)[-1], url.path, "", "")),
        "created_at": datetime.now(UTC).isoformat(),
        "status": "pending",
        "status_code": None,
        "duration_ms": None,
        "request": body,
        "response": None,
        "_started": time.monotonic(),
    }
    log.size += size
    log.calls.append(record)
    records.append(record)
    request.extensions["reqcheck_trace"] = (log, record)


async def capture_response(response):
    trace = response.request.extensions.get("reqcheck_trace")
    if trace is None:
        return
    log, record = trace
    content = await response.aread()
    body = log.body(content)
    log.size += len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    record.update(
        response=body,
        status_code=response.status_code,
        status="completed" if response.is_success else "failed",
        duration_ms=round((time.monotonic() - record.pop("_started")) * 1000),
    )


HTTP_HOOKS = {"request": [capture_request], "response": [capture_response]}
