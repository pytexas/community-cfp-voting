"""Tests for the command that runs the server."""

from typing import TYPE_CHECKING

import uvicorn

from cfp_voting import __main__ as entrypoint
from tests.voting.web import KEY

if TYPE_CHECKING:
    from pathlib import Path

    import pytest
    from fastapi import FastAPI


class TestMain:
    """The server runs as one process, writes no access log, and leaves proxy headers to the app."""

    def test_uvicorn_gets_one_worker_no_access_log_and_no_proxy_handling_of_its_own(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        talks_path = tmp_path / "talks.json"
        talks_path.write_text('[{"code": "ZQ-001", "title": "One", "description": "Text"}]', encoding="utf-8")
        config_path = tmp_path / "config.toml"
        config_path.write_text("", encoding="utf-8")
        monkeypatch.setenv("IP_HASH_KEY", KEY)
        monkeypatch.setenv("DASHBOARD_PASSWORD", "not-a-real-password")
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "votes.sqlite3"))
        monkeypatch.setenv("TALKS_PATH", str(talks_path))
        monkeypatch.setenv("CONFIG_PATH", str(config_path))
        calls: list[dict[str, object]] = []

        def fake_run(app: FastAPI, **options: object) -> None:
            """Record how uvicorn would have been started.

            Args:
                app: The app to serve. Not read.
                **options: The keyword options passed to uvicorn.run.
            """
            calls.append(options)

        monkeypatch.setattr(uvicorn, "run", fake_run)

        entrypoint.main([])

        assert calls[0]["workers"] == 1
        assert calls[0]["access_log"] is False
        assert calls[0]["proxy_headers"] is False
