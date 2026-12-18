# ABOUTME: Task runner recipes; `just check` is the local gate (no pre-commit).
# ABOUTME: `just setup` installs everything a fresh clone needs.

host := "pytexas@infra.pytx.org"
remote_dir := "/srv/pytexas/community-cfp-voting"
# The folder on the host that holds the shared compose project this service runs in.
compose_dir := "/srv/pytexas"
image := "cfp-voting"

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
    uv run pytest --numprocesses 4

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

# Build the image, run it on the example files with throwaway secrets, and check /health and the PDF.
# One talk title gets an emoji and Chinese characters, so the PDF shows whether the image has their fonts.
smoke:
    #!/usr/bin/env bash
    set -euo pipefail
    name="cfp-voting-smoke-$$"
    workdir="$(mktemp -d)"
    trap 'docker rm --force --volumes "$name" >/dev/null 2>&1 || true; rm -rf "$workdir"' EXIT
    glyphs="$(printf '\xf0\x9f\x90\x8d \xe4\xbd\xa0\xe5\xa5\xbd')"
    sed "1,/\"title\"/ s/\"title\": \"/&$glyphs /" talks.example.json > "$workdir/talks.json"
    chmod 755 "$workdir"
    chmod 644 "$workdir/talks.json"
    docker build --tag {{ image }}:smoke .
    docker run --detach --name "$name" \
        --env IP_HASH_KEY="smoke-only-key-not-a-secret-0123456789" \
        --env DASHBOARD_PASSWORD="smoke-only-password" \
        --volume "$workdir/talks.json:/config/talks.json:ro" \
        --volume "$PWD/config.example.toml:/config/config.toml:ro" \
        {{ image }}:smoke >/dev/null
    test "$(docker exec "$name" id -u)" != "0"
    docker exec -i "$name" python - <<'PY'
    import base64
    import time
    import urllib.request

    for _ in range(30):
        try:
            urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2)
            break
        except OSError:
            time.sleep(1)
    else:
        raise SystemExit("smoke: /health never answered")
    token = base64.b64encode(b"organizer:smoke-only-password").decode()
    request = urllib.request.Request(
        "http://127.0.0.1:8000/dashboard/report.pdf", headers={"Authorization": f"Basic {token}"}
    )
    body = urllib.request.urlopen(request, timeout=30).read()
    if not body.startswith(b"%PDF"):
        raise SystemExit("smoke: the report is not a PDF")
    print(f"smoke: ok, PDF of {len(body)} bytes")
    PY
    ! docker logs "$name" 2>&1 | grep --fixed-strings .notdef

# Check data/anonymized/talks.json and data/config.toml, then copy those two files to the host.
push-data:
    uv run python -m cfp_voting.content.check --talks data/anonymized/talks.json --config data/config.toml
    scp data/anonymized/talks.json {{ host }}:{{ remote_dir }}/data/anonymized/talks.json
    scp data/config.toml {{ host }}:{{ remote_dir }}/data/config.toml

# Restart the voting service on the host, so it reads the pushed talks and settings.
restart:
    ssh {{ host }} "cd {{ compose_dir }} && docker compose restart voting"

# Back up the votes on the host, copy the backup to backups/, and remove it from the host.
# The voting service is part of the shared compose project, so compose runs from compose_dir.
backup:
    #!/usr/bin/env bash
    set -euo pipefail
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    file="backup-$stamp.sqlite3"
    mkdir -p backups
    ssh {{ host }} "set -e; cd {{ compose_dir }}; \
        docker compose exec -T voting python -m cfp_voting.backup --database /data/votes.sqlite3 --output /tmp/$file; \
        docker compose cp voting:/tmp/$file {{ remote_dir }}/$file; \
        docker compose exec -T voting rm /tmp/$file"
    scp {{ host }}:{{ remote_dir }}/$file backups/$file
    ssh {{ host }} "rm {{ remote_dir }}/$file"
    echo "Saved backups/$file"
