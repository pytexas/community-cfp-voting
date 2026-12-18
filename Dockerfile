# ABOUTME: Multi-stage image; uv builds .venv in the astral uv image, runtime is python-slim.
# ABOUTME: Bump both base image tags together when the pinned Python version changes.

FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS builder

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv run scripts/fetch_assets.py \
    && .tools/tailwindcss --input src/cfp_voting/static/app.css --output src/cfp_voting/static/generated/app.css --minify
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.14-slim-bookworm

# WeasyPrint needs these to draw the PDF report. The Noto fonts cover emoji and Chinese, Japanese, and Korean
# characters in a talk title, which the bundled report fonts lack.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
        fonts-noto-color-emoji fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --system --uid 10001 --no-create-home voting \
    && mkdir /data \
    && chown voting:voting /data

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
# The migrations run from the source tree, so alembic.ini finds them where it expects.
COPY --from=builder /app/alembic.ini /app/alembic.ini
COPY --from=builder /app/src/cfp_voting/migrations /app/src/cfp_voting/migrations
ENV PATH="/app/.venv/bin:$PATH" \
    DATABASE_PATH=/data/votes.sqlite3 \
    TALKS_PATH=/config/talks.json \
    CONFIG_PATH=/config/config.toml

USER voting
VOLUME /data
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec python -m cfp_voting --host 0.0.0.0"]
