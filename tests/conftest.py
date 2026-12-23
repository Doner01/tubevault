from __future__ import annotations

import itertools
import os
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import UUID

import pytest

from fakes.terminal import Cli
from fakes.world import NOW, World
from tubevault.domain.models import (
    ArchiveItem,
    Container,
    FormatKey,
    Job,
    JobState,
    LoudnessPreset,
    RightsBasis,
)
from tubevault.infra.db import Database

VIDEO_ID = "AAAAAAAAAAA"


@pytest.fixture(autouse=True)
def _no_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("live") and os.environ.get("TUBEVAULT_LIVE") == "1":
        return

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(tmp_path / "data" / "tubevault.db")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def new_id() -> Callable[[], str]:
    counter = itertools.count(1)
    return lambda: str(UUID(int=next(counter), version=4))


@pytest.fixture
def make_job(new_id: Callable[[], str]) -> Callable[..., Job]:
    def build(**overrides: object) -> Job:
        values: dict[str, object] = {
            "id": new_id(),
            "video_id": VIDEO_ID,
            "canonical_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "format_key": FormatKey.V1080,
            "container": Container.MKV,
            "loudness_preset": LoudnessPreset.R128,
            "queue_pos": 0,
            "created_at": NOW,
            "updated_at": NOW,
        }
        return Job.model_validate(values | overrides)

    return build


@pytest.fixture
def make_item(new_id: Callable[[], str]) -> Callable[..., ArchiveItem]:
    def build(**overrides: object) -> ArchiveItem:
        item_id = new_id()
        values: dict[str, object] = {
            "id": item_id,
            "job_id": item_id,
            "video_id": VIDEO_ID,
            "canonical_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "title": "Example lecture",
            "channel": "Example Channel",
            "format_key": FormatKey.V1080,
            "container": Container.MKV,
            "loudness_preset": LoudnessPreset.R128,
            "rel_path": f"Example Channel/{item_id}.mkv",
            "size_bytes": 1000,
            "sha256": "a" * 64,
            "rights_basis": RightsBasis.CREATIVE_COMMONS,
            "completed_at": NOW,
        }
        return ArchiveItem.model_validate(values | overrides)

    return build


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    created = World(tmp_path)
    assert created.service.acquire()
    yield created
    created.close()


@pytest.fixture
def queued(world: World) -> Job:
    """A video whose details are known and which is ready to download."""
    job = world.add(loudness_preset=LoudnessPreset.R128)
    world.service.tick()
    world.workers.pop()()
    assert world.state(job) is JobState.QUEUED
    return world.job(job)


@pytest.fixture
def new_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Iterator[Cli]:
    """TubeVault before its first use."""
    created = World(tmp_path)
    yield Cli(created, capsys, monkeypatch)
    created.close()


@pytest.fixture
def cli(new_cli: Cli) -> Cli:
    """TubeVault after the user has read the notice about YouTube's terms."""
    new_cli.world.configure(tos_acknowledged_at=NOW)
    return new_cli
