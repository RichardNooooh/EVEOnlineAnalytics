# syntax=docker/dockerfile:1.7

FROM ghcr.io/astral-sh/uv:0.11.19-python3.13-trixie-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    HOME=/scratch/home \
    TMPDIR=/scratch/tmp \
    DBT_PROFILES_DIR=/app \
    DBT_PROJECT_DIR=/app \
    EVE_MARKET_TRANSFORM_PROJECT_DIR=/app \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

ARG APP_UID=10001
ARG APP_GID=10001

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid "${APP_GID}" app \
    && useradd --system \
        --uid "${APP_UID}" \
        --gid app \
        --home-dir /scratch/home \
        --shell /usr/sbin/nologin \
        app

COPY pyproject.toml uv.lock ./

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --no-install-project --no-editable

COPY README.md ./
COPY dbt_project.yml ./
COPY profiles.yml ./
COPY packages.yml package-lock.yml ./
COPY analyses ./analyses
COPY macros ./macros
COPY models ./models
COPY seeds ./seeds
COPY src ./src
COPY tests ./tests

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-default-groups --no-editable \
    && uv run --no-sync dbt deps --profiles-dir /app \
    && mkdir -p /app/.dbt /opt/eve-market/data /scratch/home /scratch/tmp \
    && chown -R app:app /app /opt/eve-market/data /scratch

USER app

ENTRYPOINT ["eve-transform"]
CMD ["--help"]
