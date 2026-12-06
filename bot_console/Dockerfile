FROM python:3.13-slim
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /bin/uv

ENV UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN touch README.md && uv sync --frozen --no-dev --no-install-project --extra bot-console

COPY bot.py ./
COPY bot_console/*.py ./bot_console/
COPY bot_console/static/ ./bot_console/static/
COPY utils/*.py ./utils/

ARG BUILD_SHA=dev
ENV BUILD_SHA=${BUILD_SHA} PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 1000:1000
CMD ["/app/.venv/bin/gunicorn", "--bind", "unix:/socket/serve.sock", "--workers", "1", "--threads", "2", "--timeout", "90", "--umask", "63", "bot_console.app:app"]
