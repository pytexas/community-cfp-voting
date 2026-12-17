# ABOUTME: Task runner recipes; `just check` is the local gate (no pre-commit).
# ABOUTME: `just setup` installs everything a fresh clone needs.

default:
    @just --list

setup:
    uv sync
    uv run playwright install chromium
    just assets

assets:
    uv run scripts/fetch_assets.py
    .tools/tailwindcss --input src/cfp_voting/static/app.css --output src/cfp_voting/static/generated/app.css --minify

check:
    uv run ruff check .
    uv run ruff format --check .
    uv run mypy .
    uv run pytest

migrate:
    uv run alembic upgrade head

fmt:
    uv run ruff format .
    uv run ruff check --fix .

test:
    uv run pytest
