#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.14"
# dependencies = [
#   "httpx>=0.27",
#   "pydantic>=2",
# ]
# ///

"""Download the pinned frontend files and the Tailwind CLI, checking each against its sha256."""

import argparse
import hashlib
import platform
import sys
import tomllib
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict

DEFAULT_MANIFEST = Path(__file__).resolve().parent / "assets.toml"
DEFAULT_OUTPUT_DIR = Path("src/cfp_voting/static/generated")
DEFAULT_TOOLS_DIR = Path(".tools")

PLATFORMS = {
    ("Linux", "x86_64"): "linux-x64",
    ("Linux", "aarch64"): "linux-arm64",
    ("Darwin", "arm64"): "macos-arm64",
}


class AssetHashError(Exception):
    """A downloaded file did not match its pinned sha256."""


class UnsupportedPlatformError(Exception):
    """The machine has no pinned Tailwind binary."""


class Asset(BaseModel):
    """One pinned download."""

    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    sha256: str
    platform: str | None = None


class Manifest(BaseModel):
    """The contents of assets.toml."""

    model_config = ConfigDict(extra="forbid")

    files: list[Asset]
    tools: list[Asset] = []


def sha256_of(data: bytes) -> str:
    """Hash bytes with sha256.

    Args:
        data: The bytes to hash.

    Returns:
        The hex digest.
    """
    return hashlib.sha256(data).hexdigest()


def current_platform(system: str | None = None, machine: str | None = None) -> str:
    """Name the Tailwind build for this machine.

    Args:
        system: Operating system name; defaults to the running one.
        machine: CPU architecture; defaults to the running one.

    Returns:
        The platform key used in assets.toml, such as "linux-x64".

    Raises:
        UnsupportedPlatformError: When no binary is pinned for the machine.
    """
    system = system or platform.system()
    machine = machine or platform.machine()
    try:
        return PLATFORMS[(system, machine)]
    except KeyError as error:
        raise UnsupportedPlatformError(f"No Tailwind binary is pinned for {system} {machine}") from error


def fetch_asset(client: httpx.Client, asset: Asset, destination: Path) -> bool:
    """Download one asset unless the file already has the pinned hash.

    Args:
        client: The HTTP client to download with.
        asset: The pinned file.
        destination: Where to write it.

    Returns:
        True when the file was downloaded, False when it was already current.

    Raises:
        AssetHashError: When the download does not match the pinned hash. Nothing is written.
        httpx.HTTPStatusError: When the server answers with an error status.
    """
    # Skip the download when the file on disk is already the pinned one
    if destination.exists() and sha256_of(destination.read_bytes()) == asset.sha256:
        return False

    # Download, then check the hash before anything touches the disk
    response = client.get(asset.url)
    response.raise_for_status()
    actual_hash = sha256_of(response.content)
    if actual_hash != asset.sha256:
        raise AssetHashError(f"{asset.name}: expected sha256 {asset.sha256} but got {actual_hash} from {asset.url}")

    # Write through a temporary name so an interrupted run never leaves a partial file
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial_path = destination.with_name(destination.name + ".part")
    partial_path.write_bytes(response.content)
    partial_path.replace(destination)
    return True


def build_client() -> httpx.Client:
    """Build the HTTP client the script downloads with.

    Returns:
        A client that follows redirects, because GitHub release downloads redirect.
    """
    return httpx.Client(follow_redirects=True, timeout=120)


def main(argv: list[str] | None = None) -> int:
    """Download every pinned file and the Tailwind CLI for this platform.

    Files fetched before a bad hash stay on disk; the bad one is never written.

    Args:
        argv: Command-line arguments; defaults to sys.argv.

    Returns:
        0 when every asset is current, 1 when a hash did not match.

    Raises:
        UnsupportedPlatformError: When no Tailwind binary is pinned for this machine.
        httpx.HTTPStatusError: When a server answers with an error status.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=DEFAULT_MANIFEST, help="TOML file listing the pinned downloads"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Folder the app serves the files from"
    )
    parser.add_argument("--tools-dir", type=Path, default=DEFAULT_TOOLS_DIR, help="Folder for the Tailwind binary")
    arguments = parser.parse_args(argv)

    # Read the manifest and pick the tool builds that fit this machine
    manifest = Manifest.model_validate(tomllib.loads(arguments.manifest.read_text()))
    tools_for_platform = [tool for tool in manifest.tools if tool.platform == current_platform()]

    # Download everything, stopping at the first bad hash
    downloads = [(asset, arguments.output_dir / asset.name) for asset in manifest.files]
    downloads += [(tool, arguments.tools_dir / tool.name) for tool in tools_for_platform]
    with build_client() as client:
        for asset, destination in downloads:
            try:
                downloaded = fetch_asset(client, asset, destination)
            except AssetHashError as error:
                print(f"error: {error}", file=sys.stderr)
                return 1
            if asset in tools_for_platform:
                destination.chmod(0o755)
            print(f"{'fetched' if downloaded else 'current'} {destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
