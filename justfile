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

# Run the app on the example files with voting open, a throwaway database, and throwaway secrets.
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    workdir="$(mktemp -d)"
    trap 'rm -rf "$workdir"' EXIT
    sed -e 's/^opens_at = .*/opens_at = 2020-01-01T00:00:00Z/' -e 's/^closes_at = .*/closes_at = ""/' \
        config.example.toml > "$workdir/config.toml"
    export IP_HASH_KEY="dev-only-key-not-a-secret-0123456789"
    export DASHBOARD_PASSWORD="dev-only-password"
    export DATABASE_PATH="$workdir/votes.sqlite3"
    export TALKS_PATH="talks.example.json"
    export CONFIG_PATH="$workdir/config.toml"
    uv run alembic upgrade head
    uv run python -m cfp_voting

fmt:
    uv run ruff format .
    uv run ruff check --fix .

test:
    uv run pytest
