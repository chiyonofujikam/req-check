FROM node:24-bookworm-slim AS ui-build
WORKDIR /ui

COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.13.12 AS uv

FROM python:3.12-slim-bookworm AS app
COPY --from=uv /uv /uvx /usr/local/bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

WORKDIR /app
COPY src/pyproject.toml src/uv.lock src/.python-version ./src/
RUN uv sync --project src --locked --no-dev --no-active

COPY src/ ./src/
COPY --from=ui-build /ui/dist ./ui/dist
RUN mkdir -p /app/inputs /app/misc /app/outputs

ENV PATH="/app/src/.venv/bin:$PATH"
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"]

CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
