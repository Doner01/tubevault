"""Installs and updates the app's own copy of yt-dlp from its official GitHub releases."""

from __future__ import annotations

import hashlib
import platform
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import httpx

from .binaries import BrokenBinary, executable_name, read_version
from .process import ProcessRunner

_LATEST: Final = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
_DOWNLOADS: Final = "https://github.com/yt-dlp/yt-dlp/releases/download"
_TAG: Final = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}(\.\d+)?")
_MAX_BYTES: Final = 200_000_000
_ASSETS: Final = {
    ("win32", "x64"): "yt-dlp.exe",
    ("win32", "x86"): "yt-dlp_x86.exe",
    ("win32", "arm64"): "yt-dlp_arm64.exe",
    ("darwin", "x64"): "yt-dlp_macos",
    ("darwin", "arm64"): "yt-dlp_macos",
    ("linux", "x64"): "yt-dlp_linux",
    ("linux", "arm64"): "yt-dlp_linux_aarch64",
    ("musl", "x64"): "yt-dlp_musllinux",
    ("musl", "arm64"): "yt-dlp_musllinux_aarch64",
}
_MACHINES: Final = {
    "amd64": "x64",
    "x86_64": "x64",
    "x86": "x86",
    "i386": "x86",
    "i686": "x86",
    "arm64": "arm64",
    "aarch64": "arm64",
}


class UpdateFailed(Exception):
    """The installed copy was left as it was. The message is safe to show to the user."""


@dataclass(frozen=True)
class UpdateResult:
    version: str
    path: Path


def asset_name(system: str | None = None, machine: str | None = None) -> str:
    """The release file for this computer."""
    if system is None:
        musl = sys.platform == "linux" and platform.libc_ver()[0] != "glibc"
        system = "musl" if musl else sys.platform
    kind = _MACHINES.get((machine or platform.machine()).lower(), "")
    try:
        return _ASSETS[system, kind]
    except KeyError:
        raise UpdateFailed(
            "yt-dlp has no ready-made program for this computer. Install it yourself and "
            "choose its file."
        ) from None


def http_client() -> httpx.Client:
    return httpx.Client(timeout=30, headers={"User-Agent": "TubeVault"})


class YtDlpUpdater:
    """The caller must make sure no job is running."""

    def __init__(
        self,
        client: httpx.Client,
        runner: ProcessRunner,
        managed_dir: Path,
        asset: str | None = None,
    ) -> None:
        self._client = client
        self._runner = runner
        self._asset = asset
        self._dir = managed_dir
        self._current = managed_dir / executable_name("yt-dlp")
        self._previous = managed_dir / f"previous-{self._current.name}"

    def latest_version(self) -> str:
        try:
            tag = self._get(_LATEST).json().get("tag_name")
        except (ValueError, AttributeError) as exc:
            raise UpdateFailed("GitHub's answer could not be read. Try again later.") from exc
        if not isinstance(tag, str) or not _TAG.fullmatch(tag):
            raise UpdateFailed("GitHub's answer could not be read. Try again later.")
        return tag

    def update(self) -> UpdateResult:
        """Download, check and test the newest release before it replaces anything."""
        asset = self._asset or asset_name()
        tag = self.latest_version()
        expected = self._published_hash(tag, asset)
        self._dir.mkdir(parents=True, exist_ok=True)
        # A folder next to the target keeps the final swap on one disk, so it is atomic.
        with tempfile.TemporaryDirectory(dir=self._dir, prefix=".update-") as folder:
            fresh = Path(folder) / self._current.name
            if self._download(f"{_DOWNLOADS}/{tag}/{asset}", fresh) != expected:
                raise UpdateFailed("The download did not match its checksum. Try again.")
            fresh.chmod(0o755)
            try:
                version = read_version(self._runner, "yt-dlp", fresh)
            except BrokenBinary as exc:
                raise UpdateFailed(f"The new yt-dlp does not work here. {exc}") from exc
            try:
                self._keep_previous(Path(folder))
                fresh.replace(self._current)
            except OSError as exc:
                raise UpdateFailed(
                    "yt-dlp could not be replaced. Close programs using it and try again."
                ) from exc
        return UpdateResult(version, self._current)

    def rollback(self) -> bool:
        """Put the previous version back. Returns False if there is none."""
        if not self._previous.is_file():
            return False
        self._previous.replace(self._current)
        return True

    def _keep_previous(self, folder: Path) -> None:
        if self._current.is_file():
            copy = folder / "previous"
            shutil.copy2(self._current, copy)
            copy.replace(self._previous)

    def _published_hash(self, tag: str, asset: str) -> str:
        for line in self._get(f"{_DOWNLOADS}/{tag}/SHA2-256SUMS").text.splitlines():
            digest, _, name = line.partition(" ")
            if name.strip().lstrip("*") == asset and re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                return digest.lower()
        raise UpdateFailed("The release has no checksum for this computer's file.")

    def _get(self, url: str) -> httpx.Response:
        try:
            response = self._follow(url)
            try:
                response.read()
            finally:
                response.close()
        except httpx.HTTPError as exc:
            raise UpdateFailed("GitHub could not be reached. Check your connection.") from exc
        return response

    def _download(self, url: str, target: Path) -> str:
        """Save a file and return its SHA-256."""
        digest = hashlib.sha256()
        size = 0
        try:
            response = self._follow(url)
            try:
                with target.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > _MAX_BYTES:
                            raise UpdateFailed("The download is larger than expected.")
                        digest.update(chunk)
                        handle.write(chunk)
            finally:
                response.close()
        except httpx.HTTPError as exc:
            raise UpdateFailed("The download was interrupted. Try again.") from exc
        except OSError as exc:
            raise UpdateFailed(f"The download could not be saved: {exc.strerror}.") from exc
        return digest.hexdigest()

    def _follow(self, url: str) -> httpx.Response:
        """Open a URL, following redirects only between GitHub's own HTTPS hosts."""
        target = httpx.URL(url)
        for _ in range(5):
            host = target.host
            trusted = host in ("github.com", "api.github.com") or host.endswith(
                ".githubusercontent.com"
            )
            if target.scheme != "https" or not trusted:
                raise UpdateFailed("GitHub sent the download to an unexpected address.")
            response = self._client.send(self._client.build_request("GET", target), stream=True)
            if not response.has_redirect_location:
                if response.is_error:
                    response.close()
                    response.raise_for_status()
                return response
            target = response.url.join(response.headers["location"])
            response.close()
        raise UpdateFailed("GitHub redirected the download too many times.")
