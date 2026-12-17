"""Tests for the pinned asset downloader in scripts/fetch_assets.py."""

import hashlib
import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "fetch_assets.py"


def load_script() -> ModuleType:
    """Import the script by path, because scripts/ is not a package.

    Returns:
        The loaded fetch_assets module.
    """
    spec = importlib.util.spec_from_file_location("fetch_assets", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_assets"] = module
    spec.loader.exec_module(module)
    return module


fetch_assets = load_script()

BODY = b"console.log('invented asset');"
BODY_HASH = hashlib.sha256(BODY).hexdigest()


def make_client(requests_seen: list[str]) -> httpx.Client:
    """Build a client whose transport answers every request with BODY and records the URL.

    Args:
        requests_seen: List that receives the URL of each request.

    Returns:
        A client that never touches the network.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        return httpx.Response(200, content=BODY)

    return httpx.Client(transport=httpx.MockTransport(handler))


class TestFetchAsset:
    """fetch_asset downloads one pinned file and checks its hash."""

    def test_right_hash_is_written(self, tmp_path: Path) -> None:
        asset = fetch_assets.Asset(name="a.js", url="https://example.test/a.js", sha256=BODY_HASH)
        destination = tmp_path / "a.js"

        downloaded = fetch_assets.fetch_asset(make_client([]), asset, destination)

        assert downloaded is True
        assert destination.read_bytes() == BODY

    def test_wrong_hash_raises_and_leaves_no_file(self, tmp_path: Path) -> None:
        asset = fetch_assets.Asset(name="a.js", url="https://example.test/a.js", sha256="0" * 64)
        destination = tmp_path / "a.js"

        with pytest.raises(fetch_assets.AssetHashError, match="a.js"):
            fetch_assets.fetch_asset(make_client([]), asset, destination)

        assert list(tmp_path.iterdir()) == []

    def test_file_with_right_hash_is_not_downloaded_again(self, tmp_path: Path) -> None:
        asset = fetch_assets.Asset(name="a.js", url="https://example.test/a.js", sha256=BODY_HASH)
        destination = tmp_path / "a.js"
        destination.write_bytes(BODY)
        requests_seen: list[str] = []

        downloaded = fetch_assets.fetch_asset(make_client(requests_seen), asset, destination)

        assert downloaded is False
        assert requests_seen == []

    def test_file_with_old_hash_is_replaced(self, tmp_path: Path) -> None:
        asset = fetch_assets.Asset(name="a.js", url="https://example.test/a.js", sha256=BODY_HASH)
        destination = tmp_path / "a.js"
        destination.write_bytes(b"an older version")

        downloaded = fetch_assets.fetch_asset(make_client([]), asset, destination)

        assert downloaded is True
        assert destination.read_bytes() == BODY


class TestPlatform:
    """current_platform names the Tailwind binary build for this machine."""

    @pytest.mark.parametrize(
        ("system", "machine", "expected"),
        [
            ("Linux", "x86_64", "linux-x64"),
            ("Linux", "aarch64", "linux-arm64"),
            ("Darwin", "arm64", "macos-arm64"),
        ],
    )
    def test_known_platforms(self, system: str, machine: str, expected: str) -> None:
        assert fetch_assets.current_platform(system, machine) == expected

    def test_unknown_platform_raises(self) -> None:
        with pytest.raises(fetch_assets.UnsupportedPlatformError, match="Windows"):
            fetch_assets.current_platform("Windows", "AMD64")


class TestMain:
    """main reads a manifest and fills the output and tools folders."""

    def write_manifest(self, tmp_path: Path, platform: str) -> Path:
        """Write a manifest with one file and tools for two platforms.

        Args:
            tmp_path: Folder to write assets.toml into.
            platform: Platform key whose tool entry carries the right hash.

        Returns:
            The path of the manifest.
        """
        manifest_path = tmp_path / "assets.toml"
        manifest_path.write_text(
            f"""
[[files]]
name = "a.js"
url = "https://example.test/a.js"
sha256 = "{BODY_HASH}"

[[tools]]
name = "tailwindcss"
platform = "{platform}"
url = "https://example.test/tailwindcss-{platform}"
sha256 = "{BODY_HASH}"

[[tools]]
name = "tailwindcss"
platform = "other-platform"
url = "https://example.test/tailwindcss-other"
sha256 = "{"0" * 64}"
"""
        )
        return manifest_path

    def test_fetches_files_and_the_tool_for_this_platform(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        requests_seen: list[str] = []
        monkeypatch.setattr(fetch_assets, "build_client", lambda: make_client(requests_seen))
        monkeypatch.setattr(fetch_assets, "current_platform", lambda: "linux-x64")
        manifest_path = self.write_manifest(tmp_path, "linux-x64")
        output_dir = tmp_path / "generated"
        tools_dir = tmp_path / "tools"

        exit_code = fetch_assets.main(
            ["--manifest", str(manifest_path), "--output-dir", str(output_dir), "--tools-dir", str(tools_dir)]
        )

        assert exit_code == 0
        assert (output_dir / "a.js").read_bytes() == BODY
        assert (tools_dir / "tailwindcss").read_bytes() == BODY
        assert (tools_dir / "tailwindcss").stat().st_mode & 0o111
        assert requests_seen == ["https://example.test/a.js", "https://example.test/tailwindcss-linux-x64"]

    def test_bad_hash_exits_nonzero(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(fetch_assets, "build_client", lambda: make_client([]))
        monkeypatch.setattr(fetch_assets, "current_platform", lambda: "linux-x64")
        manifest_path = tmp_path / "assets.toml"
        manifest_path.write_text(
            f'[[files]]\nname = "a.js"\nurl = "https://example.test/a.js"\nsha256 = "{"1" * 64}"\n'
        )

        exit_code = fetch_assets.main(
            [
                "--manifest",
                str(manifest_path),
                "--output-dir",
                str(tmp_path / "out"),
                "--tools-dir",
                str(tmp_path / "t"),
            ]
        )

        assert exit_code == 1
        assert not (tmp_path / "out" / "a.js").exists()
