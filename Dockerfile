FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
RUN useradd --uid 1000 --create-home app \
    && mkdir -p /app/data /app/reports \
    && chown -R app:app /app
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY config ./config
COPY database ./database
COPY scripts ./scripts
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
CMD ["sh", "-c", "python scripts/generate_data.py && python scripts/run_pipeline.py"]
