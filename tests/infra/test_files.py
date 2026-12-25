from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from tubevault.domain.models import ArchiveItem, Job
from tubevault.infra.files import FileStore, UnsafePath, free_bytes, sha256_file, write_atomic

MakeJob = Callable[..., Job]


def nothing_taken(_rel_path: str) -> bool:
    return False


@pytest.fixture
def files(tmp_path: Path) -> FileStore:
    store = FileStore(tmp_path / "library")
    store.prepare()
    return store


def choose(
    files: FileStore, job: Job, taken: set[str] | None = None, *, other: bool = False
) -> str:
    path = files.choose_media_path(
        job, "mkv", is_taken=lambda rel: rel in (taken or set()), other_versions=other
    )
    return files.relative(path)


def test_an_interrupted_write_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "file.txt"
    write_atomic(path, b"old")

    def refuse(*_: object) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(PermissionError):
        write_atomic(path, b"new")
    assert path.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [path]


def test_hashing_can_be_stopped(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"x" * 3_000_000)
    assert sha256_file(path) == hashlib.sha256(b"x" * 3_000_000).hexdigest()

    def stop() -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        sha256_file(path, stop)
    assert free_bytes(tmp_path) > 0


def test_an_existing_or_remembered_file_is_never_reused(
    files: FileStore, make_job: MakeJob
) -> None:
    job = make_job(title="T", channel="C")
    first = choose(files, job)
    assert first == "C/T [AAAAAAAAAAA].mkv"
    (files.library / first).write_text("x")
    second = choose(files, job)
    assert second == "C/T [AAAAAAAAAAA] (v1080).mkv"
    third = choose(files, job, {second})
    assert third == "C/T [AAAAAAAAAAA] (v1080 r128).mkv"
    assert choose(files, job, {second, third}) == "C/T [AAAAAAAAAAA] (v1080 r128 2).mkv"
    assert choose(files, make_job(title="U", channel="C"), other=True).endswith("(v1080).mkv")


@pytest.mark.parametrize(
    ("channel", "folder"),
    [
        ("Study Vault", "Study Vault_"),
        (".staging", ".staging_"),
        ("../..", ".._"),
        (None, "Unknown channel"),
        ("AUX", "_AUX"),
    ],
)
def test_a_channel_cannot_take_over_another_folder(
    files: FileStore, make_job: MakeJob, channel: str | None, folder: str
) -> None:
    assert choose(files, make_job(title="T", channel=channel)).split("/")[0] == folder


def test_a_move_never_overwrites(files: FileStore) -> None:
    source, target = files.library / "a", files.library / "b"
    source.write_text("new")
    target.write_text("old")
    with pytest.raises(FileExistsError):
        files.move_into_place(source, target)
    assert (source.read_text(), target.read_text()) == ("new", "old")


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has a rename that refuses")
def test_a_move_never_overwrites_a_file_that_appears_meanwhile(
    files: FileStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two jobs for one video can pick the same name before either has moved its file."""
    source, target = files.library / "a", files.library / "b"
    source.write_text("new")
    target.write_text("old")
    monkeypatch.setattr(Path, "exists", lambda _self: False)
    with pytest.raises(FileExistsError):
        files.move_into_place(source, target)
    assert (source.read_text(), target.read_text()) == ("new", "old")


def test_the_path_limit_counts_what_windows_counts(files: FileStore, make_job: MakeJob) -> None:
    """Section 5.4: under 240 characters. Windows counts an emoji as two."""
    job = make_job(title="t" * 400, channel="\U0001f600" * 20)
    path = files.choose_media_path(job, "mkv", is_taken=nothing_taken, other_versions=False)
    assert len(str(path).encode("utf-16-le")) // 2 <= 239
    assert len(str(path)) >= 200


def test_nothing_outside_the_library_is_opened(
    files: FileStore, make_item: Callable[..., ArchiveItem], tmp_path: Path
) -> None:
    with pytest.raises(UnsafePath):
        files.media_path(make_item().model_copy(update={"rel_path": "../secret.txt"}))
    source = files.library / "a"
    source.write_text("x")
    with pytest.raises(UnsafePath):
        files.move_into_place(source, tmp_path / "elsewhere.mkv")


@pytest.mark.parametrize("name", ["..", "../../etc", "", "not a uuid"])
def test_only_job_ids_name_a_staging_folder(files: FileStore, name: str) -> None:
    with pytest.raises(ValueError, match="UUID"):
        files.delete_staging(name)
