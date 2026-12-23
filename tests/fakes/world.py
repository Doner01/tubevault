"""A simulated computer for engine tests."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx

from fakes.tools import FakeTools
from tubevault.domain.models import (
    ArchiveItem,
    ArchiveQuery,
    Job,
    JobEvent,
    JobFilter,
    JobOptions,
    JobState,
)
from tubevault.engine.events import Event
from tubevault.engine.runtime import Runtime
from tubevault.engine.service import AddStatus, Service
from tubevault.infra.paths import AppPaths
from tubevault.infra.process import ProcessRunner
from tubevault.infra.redact import Redactor
from tubevault.infra.secrets import SecretStore

GB = 1_000_000_000
A, B, C = "AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC"
NOW = datetime(2026, 12, 22, 11, 40, tzinfo=UTC)


def link(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _refuse_sim(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"tests must not contact Sim: {request.method} {request.url}")


class FakeKeyring:
    """In-memory stand-in for the OS keychain."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        from keyring.errors import PasswordDeleteError

        if (service, username) not in self.values:
            raise PasswordDeleteError("missing")
        del self.values[(service, username)]


class World:
    """One computer with a fake clock, a fake disk and fake programs.

    Workers run on the test's thread, between ticks, so nothing depends on timing.
    """

    def __init__(
        self,
        root: Path,
        *,
        first_id: int = 1,
        runner: ProcessRunner | None = None,
        process_started_at: Callable[[int], float | None] = lambda _pid: 1000.0,
        stop_orphan: Callable[[int, float], bool] = lambda _pid, _started_at: True,
        sim_transport: httpx.BaseTransport | None = None,
        sim_env: dict[str, str] | None = None,
        keyring: FakeKeyring | None = None,
        use_keychain: bool = True,
        use_system_keyring: bool = False,
        redactor: Redactor | None = None,
    ) -> None:
        self.root = root
        self._runner = runner
        self._process_started_at = process_started_at
        self._stop_orphan = stop_orphan
        self.sim_transport: httpx.BaseTransport = sim_transport or httpx.MockTransport(_refuse_sim)
        self.sim_env: dict[str, str] = {} if sim_env is None else sim_env
        self.keyring = keyring if keyring is not None else FakeKeyring()
        self.secrets = SecretStore(
            env=self.sim_env,
            backend=self.keyring if use_keychain and not use_system_keyring else None,
            use_system_keyring=use_system_keyring,
        )
        self.redactor = redactor
        self.library = root / "library"
        self.staging_root = self.library / ".staging"
        self.paths = AppPaths(root / "config", root / "data", root / "cache", root / "logs")
        self.tools = FakeTools(root / "bin")
        self.now = NOW
        self.free = 500 * GB
        self.slept: list[float] = []
        self.orphans: list[tuple[int, float]] = []
        self.workers: list[Callable[[], None]] = []
        self.events: list[Event] = []
        self._start = self.now
        self._ids = itertools.count(first_id)
        self.service = self.open()

    def _new_id(self) -> str:
        return str(UUID(int=next(self._ids), version=4))

    def runtime(self) -> Runtime:
        def stop_orphan(pid: int, started_at: float) -> bool:
            self.orphans.append((pid, started_at))
            return self._stop_orphan(pid, started_at)

        return Runtime(
            now=lambda: self.now,
            monotonic=lambda: (self.now - self._start).total_seconds(),
            sleep=self.slept.append,
            free_bytes=lambda _folder: self.free,
            new_id=self._new_id,
            process_started_at=self._process_started_at,
            stop_orphan=stop_orphan,
            start_worker=lambda _name, work: self.workers.append(work),
            start_helper=lambda _name, work: work(),
        )

    def open(self) -> Service:
        service = Service(
            self.paths,
            default_library=self.library,
            runner=self._runner or self.tools,
            runtime=self.runtime(),
            which=self.tools.which,
            thumbnails=lambda _url: None,
            secrets=self.secrets,
            sim_transport=self.sim_transport,
            redactor=self.redactor,
        )
        service.subscribe(self.events.append)
        return service

    def close(self) -> None:
        """End the test, even if it left a worker that never ran."""
        self.workers.clear()
        self.service._scheduler._active.clear()
        self.service.close()

    def crash(self) -> None:
        """The process is gone, and nothing was tidied up."""
        self.workers.clear()
        self.service._lock.release()

    def restart(self) -> None:
        """Crash, then start TubeVault again."""
        self.crash()
        self.service._db.close()
        self.service = self.open()
        assert self.service.acquire()

    def configure(self, **changes: object) -> None:
        settings = self.service.settings
        self.service.save_settings(settings.model_validate(settings.model_dump() | changes))

    def add_ready(self, video_id: str = A, **options: object) -> Job:
        """Add a video and read its details, so that it only waits for its download."""
        job = self.add(video_id, **options)
        self.service._scheduler._look = False
        self.tick()
        assert self.state(job) is JobState.QUEUED, self.job(job)
        return self.job(job)

    def add(self, video_id: str = A, **options: object) -> Job:
        result = self.service.add_url(link(video_id), JobOptions.model_validate(options))
        assert result.status is AddStatus.CREATED
        assert result.job is not None
        return result.job

    def tick(self) -> int:
        """One tick, then everything it started, to the end. Returns how many jobs ran."""
        self.service.tick()
        workers, self.workers[:] = list(self.workers), []
        for work in workers:
            work()
        return len(workers)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def run(self, limit: int = 50) -> None:
        """Tick until nothing starts any more, passing the gap between jobs."""
        idle = 0
        for _ in range(limit):
            idle = 0 if self.tick() else idle + 1
            if idle == 2:
                return
            self.advance(10)
        raise AssertionError("the queue never became idle")

    def job(self, job: Job | str) -> Job:
        return self.service.get_job(job if isinstance(job, str) else job.id)

    def state(self, job: Job) -> JobState:
        return self.job(job).state

    def jobs(self, *states: JobState) -> list[Job]:
        return self.service.list_jobs(JobFilter(states=frozenset(states) if states else None))

    def codes(self, job: Job) -> list[str]:
        return [event.code for event in self.log(job)]

    def log(self, job: Job) -> list[JobEvent]:
        return self.service.job_events(job.id)

    def query(self) -> ArchiveQuery:
        return ArchiveQuery()

    def items(self) -> list[ArchiveItem]:
        return self.service.search_archive(ArchiveQuery())

    def media(self) -> list[Path]:
        """Every media file in the library, wherever it is, except in staging."""
        return sorted(
            path
            for path in self.library.rglob("*")
            if path.is_file()
            and ".staging" not in path.parts
            and path.suffix not in {".md", ".jsonl"}
        )

    def staging(self, job: Job) -> Path:
        return self.staging_root / job.id

    def parts(self, job: Job) -> list[Path]:
        return sorted(self.staging(job).rglob("*.part"))
