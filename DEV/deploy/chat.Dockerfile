# Built from DEV/. Dedicated async chat & WebSocket container.
FROM ghcr.io/astral-sh/uv:0.11 AS uv

FROM python:3.13-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/npa_api npa_api
COPY backend/npa_chat npa_chat
RUN uv sync --locked --no-dev

FROM python:3.13-slim
RUN useradd --system --no-create-home app
COPY --from=build /app /app
WORKDIR /app/backend
ENV PATH=/app/backend/.venv/bin:$PATH PYTHONUNBUFFERED=1
USER app
CMD ["npa-chat"]
