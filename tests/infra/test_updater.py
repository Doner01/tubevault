from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from fakes.runner import FakeProcess, FakeRunner, out
from tubevault.infra.binaries import executable_name
from tubevault.infra.updater import UpdateFailed, YtDlpUpdater, asset_name

TAG = "2026.12.12"
NEW = b"new program"
CDN = "https://release-assets.githubusercontent.com/file"
Handler = Callable[[httpx.Request], httpx.Response]


def github(
    *,
    digest: str | None = None,
    tag: object = TAG,
    location: str = CDN,
    body: bytes = NEW,
) -> Handler:
    digest = digest or hashlib.sha256(NEW).hexdigest()
    base = f"https://github.com/yt-dlp/yt-dlp/releases/download/{TAG}"
    pages = {
        "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest": httpx.Response(
            200, json={"tag_name": tag}
        ),
        f"{base}/SHA2-256SUMS": httpx.Response(
            200, text=f"{'0' * 64}  yt-dlp_x86.exe\n{digest}  yt-dlp.exe\n"
        ),
        f"{base}/yt-dlp.exe": httpx.Response(302, headers={"location": location}),
        CDN: httpx.Response(200, content=body),
    }
    return lambda request: pages.get(str(request.url), httpx.Response(404))


@pytest.fixture
def managed(tmp_path: Path) -> Path:
    folder = tmp_path / "managed"
    folder.mkdir()
    (folder / executable_name("yt-dlp")).write_bytes(b"old program")
    return folder


def updater(managed: Path, handler: Handler, *processes: FakeProcess | OSError) -> YtDlpUpdater:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return YtDlpUpdater(client, FakeRunner(list(processes)), managed, asset="yt-dlp.exe")


def good() -> FakeProcess:
    return FakeProcess(out(TAG))


def test_an_update_keeps_the_previous_version(managed: Path) -> None:
    current = managed / executable_name("yt-dlp")
    update = updater(managed, github(), good())
    result = update.update()
    assert (result.version, result.path) == (TAG, current)
    assert current.read_bytes() == NEW
    assert len(list(managed.iterdir())) == 2
    assert update.rollback()
    assert current.read_bytes() == b"old program"
    assert not update.rollback()


def test_a_first_install_works(tmp_path: Path) -> None:
    folder = tmp_path / "new" / "folder"
    updater(folder, github(), good()).update()
    assert [p.name for p in folder.iterdir()] == [executable_name("yt-dlp")]


def offline(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no route")


@pytest.mark.parametrize(
    ("handler", "process", "message"),
    [
        (github(digest="f" * 64), good(), "checksum"),
        (github(body=NEW + b"!"), good(), "checksum"),
        (github(), FakeProcess(exit_code=1), "does not work"),
        (github(), FakeProcess(out("not a version")), "does not work"),
        (github(), OSError(8, "Exec format error"), "does not work"),
        (github(digest="short"), good(), "no checksum"),
        (github(tag="../../evil"), good(), "could not be read"),
        (github(tag=None), good(), "could not be read"),
        (github(location="http://release-assets.githubusercontent.com/file"), good(), "unexpected"),
        (github(location="https://evil.example/githubusercontent.com"), good(), "unexpected"),
        (github(location="/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp.exe"), good(), "many"),
        (lambda _request: httpx.Response(500), good(), "could not be reached"),
        (lambda _request: httpx.Response(200, text="<html>"), good(), "could not be read"),
        (offline, good(), "could not be reached"),
    ],
    ids=range(14),
)
def test_t11_a_bad_update_leaves_the_old_copy_working(
    managed: Path, handler: Handler, process: FakeProcess | OSError, message: str
) -> None:
    with pytest.raises(UpdateFailed, match=message):
        updater(managed, handler, process).update()
    assert [p.name for p in managed.iterdir()] == [executable_name("yt-dlp")]
    assert (managed / executable_name("yt-dlp")).read_bytes() == b"old program"


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("win32", "AMD64", "yt-dlp.exe"),
        ("win32", "ARM64", "yt-dlp_arm64.exe"),
        ("darwin", "arm64", "yt-dlp_macos"),
        ("linux", "x86_64", "yt-dlp_linux"),
        ("musl", "aarch64", "yt-dlp_musllinux_aarch64"),
    ],
)
def test_the_right_file_is_chosen(system: str, machine: str, expected: str) -> None:
    assert asset_name(system, machine) == expected


def test_an_unsupported_computer_gets_a_clear_message() -> None:
    with pytest.raises(UpdateFailed, match="choose its file"):
        asset_name("linux", "riscv64")
