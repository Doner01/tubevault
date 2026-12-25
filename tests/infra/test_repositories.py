from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest

from fakes.world import NOW
from tubevault.domain.models import (
    ArchiveItem,
    ArchiveQuery,
    Batch,
    BatchKind,
    Container,
    ControlRequest,
    FormatKey,
    Job,
    JobFilter,
    JobState,
    Loudness,
    LoudnessPreset,
    OutboxEntry,
    OutboxState,
    Progress,
    RightsBasis,
    Stage,
    VaultStatus,
)
from tubevault.domain.states import InvalidTransition
from tubevault.infra.db import Database
from tubevault.infra.repositories import (
    ArchiveRepository,
    BatchRepository,
    DuplicateArchiveItem,
    DuplicateJob,
    JobRepository,
    NotFound,
    OutboxRepository,
)

MakeJob = Callable[..., Job]
MakeItem = Callable[..., ArchiveItem]
CC = RightsBasis.CREATIVE_COMMONS


@pytest.fixture
def jobs(db: Database) -> JobRepository:
    return JobRepository(db, lambda: NOW)


@pytest.fixture
def archive(db: Database) -> ArchiveRepository:
    return ArchiveRepository(db)


def move(jobs: JobRepository, job: Job, *states: JobState, **changes: Any) -> Job:
    for state in states:
        job = jobs.transition(job.id, state, code="TEST", message="test", **changes)
        changes = {}
    return job


def test_a_full_job_survives_a_round_trip(
    db: Database, jobs: JobRepository, make_job: MakeJob, new_id: Callable[[], str]
) -> None:
    batch = Batch(id=new_id(), kind=BatchKind.PLAYLIST, title="Course", created_at=NOW)
    BatchRepository(db).add(batch)
    job = make_job(
        batch_id=batch.id,
        title="Лекция <b>1</b>",
        upload_date=date(2026, 1, 15),
        metadata={"tags": ["ўзбек"], "n": None},
        progress=Progress(percent=12.5, downloaded_bytes=10),
        rights_basis=CC,
        next_attempt_at=NOW,
    )
    stored = jobs.add(job)
    assert jobs.get(job.id) == stored == job.model_copy(update={"queue_pos": 1})
    assert BatchRepository(db).get(batch.id) == batch
    assert jobs.list_jobs(JobFilter(batch_id=batch.id)) == [stored]


def test_jobs_are_listed_in_queue_order_and_filtered(
    jobs: JobRepository, make_job: MakeJob
) -> None:
    first = jobs.add(make_job(video_id="B" * 11))
    second = jobs.add(make_job(video_id="A" * 11, rights_basis=CC, state=JobState.QUEUED))
    assert jobs.list_jobs() == [first, second]
    assert jobs.list_jobs(JobFilter(states=frozenset({JobState.QUEUED}))) == [second]
    assert jobs.list_jobs(JobFilter(states=frozenset())) == []


def test_the_same_combination_cannot_be_queued_twice(
    jobs: JobRepository, make_job: MakeJob
) -> None:
    job = jobs.add(make_job())
    with pytest.raises(DuplicateJob):
        jobs.add(make_job())
    jobs.add(make_job(format_key=FormatKey.V720))
    key = (job.video_id, job.format_key, job.container, job.loudness_preset)
    assert jobs.find_active(*key) == job
    move(jobs, job, JobState.CANCELLED)
    assert jobs.find_active(*key) is None
    jobs.add(make_job())


def test_retrying_a_failed_job_that_was_added_again_is_a_duplicate(
    jobs: JobRepository, make_job: MakeJob
) -> None:
    old = move(jobs, jobs.add(make_job(rights_basis=CC)), JobState.FAILED)
    jobs.add(make_job())
    with pytest.raises(DuplicateJob):
        move(jobs, old, JobState.QUEUED)
    assert jobs.get(old.id).state is JobState.FAILED


def test_a_failed_probe_can_be_retried_without_rights(
    jobs: JobRepository, make_job: MakeJob
) -> None:
    job = move(jobs, jobs.add(make_job()), JobState.FAILED, error_code="NETWORK", attempt=3)
    assert (job.error_code, job.attempt) == ("NETWORK", 3)
    with pytest.raises(InvalidTransition):
        move(jobs, job, JobState.QUEUED)
    job = move(jobs, job, JobState.PROBING)
    assert (job.error_code, job.attempt) == (None, 0)


def test_rights_and_state_change_together(jobs: JobRepository, make_job: MakeJob) -> None:
    job = move(jobs, jobs.add(make_job()), JobState.NEEDS_REVIEW)
    job = move(
        jobs,
        job,
        JobState.QUEUED,
        rights_basis=RightsBasis.PUBLIC_DOMAIN,
        rights_evidence="NASA film",
        rights_confirmed_at=NOW,
    )
    assert (job.state, job.rights_evidence) == (JobState.QUEUED, "NASA film")


def test_rights_cannot_be_removed_from_a_queued_job(jobs: JobRepository, make_job: MakeJob) -> None:
    job = jobs.add(make_job(rights_basis=CC, state=JobState.QUEUED))
    with pytest.raises(InvalidTransition):
        move(jobs, job, JobState.RUNNING, rights_basis=None)


def test_a_state_change_and_its_event_are_saved_together(
    db: Database, jobs: JobRepository, make_job: MakeJob
) -> None:
    job = jobs.add(make_job())
    move(jobs, job, JobState.NEEDS_REVIEW)
    assert [event.code for event in jobs.events(job.id)] == ["ADDED", "TEST"]
    with db.transaction() as connection:
        connection.execute(
            "CREATE TRIGGER no_events BEFORE INSERT ON job_events "
            "BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="refused"):
        move(jobs, job, JobState.CANCELLED)
    assert jobs.get(job.id).state is JobState.NEEDS_REVIEW


def test_a_refused_step_writes_nothing(jobs: JobRepository, make_job: MakeJob) -> None:
    job = jobs.add(make_job())
    with pytest.raises(InvalidTransition):
        move(jobs, job, JobState.COMPLETED)
    assert jobs.get(job.id) == job
    assert len(jobs.events(job.id)) == 1


def test_stale_fields_are_cleared_when_a_job_stops(jobs: JobRepository, make_job: MakeJob) -> None:
    job = jobs.add(make_job(rights_basis=CC, state=JobState.QUEUED))
    move(jobs, job, JobState.RUNNING, worker_pid=42, worker_started_at=1.5)
    jobs.set_stage(job.id, Stage.DOWNLOAD)
    jobs.set_progress(job.id, Progress(percent=40))
    jobs.request_control(job.id, ControlRequest.PAUSE)
    assert jobs.get(job.id).control_request is ControlRequest.PAUSE

    paused = move(jobs, job, JobState.PAUSED)
    assert (paused.worker_pid, paused.worker_started_at, paused.control_request) == (None,) * 3
    assert paused.progress == Progress(percent=40)
    assert paused.stage is Stage.DOWNLOAD

    queued = move(jobs, job, JobState.QUEUED)
    assert (queued.stage, queued.progress) == (None, None)


@pytest.mark.parametrize("asked", list(ControlRequest))
def test_a_request_lasts_until_the_engine_has_followed_it(
    jobs: JobRepository, make_job: MakeJob, asked: ControlRequest
) -> None:
    """Section 3: another process writes the request and the engine reads it 500 ms later.

    A step the engine takes in between, such as starting the job, must not erase it.
    """
    job = jobs.add(make_job(rights_basis=CC, state=JobState.QUEUED))
    jobs.request_control(job.id, asked)
    started = move(jobs, job, JobState.RUNNING)
    assert started.control_request is asked
    assert jobs.with_control_request() == [started]
    waiting = move(jobs, job, JobState.RETRY_WAIT, next_attempt_at=NOW)
    again = move(jobs, job, JobState.QUEUED)
    assert (waiting.control_request, again.control_request) == (asked, asked)
    failed = move(jobs, job, JobState.RUNNING, JobState.FAILED)
    assert failed.control_request is asked


@pytest.mark.parametrize(
    ("asked", "path", "left"),
    [
        (ControlRequest.PAUSE, [JobState.PAUSED], None),
        (ControlRequest.PAUSE, [JobState.CANCELLED], None),
        (ControlRequest.CANCEL, [JobState.CANCELLED], None),
        (ControlRequest.CANCEL, [JobState.RUNNING, JobState.COMPLETED], None),
        # A guard such as low disk space pauses a job that the user asked to cancel.
        (ControlRequest.CANCEL, [JobState.PAUSED], ControlRequest.CANCEL),
    ],
)
def test_a_request_ends_when_the_step_settles_it(
    jobs: JobRepository,
    make_job: MakeJob,
    asked: ControlRequest,
    path: list[JobState],
    left: ControlRequest | None,
) -> None:
    job = jobs.add(make_job(rights_basis=CC, state=JobState.QUEUED))
    jobs.request_control(job.id, asked)
    assert move(jobs, job, *path).control_request is left


@pytest.mark.parametrize("state", [JobState.PAUSED, JobState.FAILED])
def test_resuming_or_retrying_drops_an_older_request(
    jobs: JobRepository, make_job: MakeJob, state: JobState
) -> None:
    """Only the user takes a job out of these states, and that is the newer wish."""
    job = jobs.add(make_job(rights_basis=CC, state=state))
    jobs.request_control(job.id, ControlRequest.PAUSE)
    assert move(jobs, job, JobState.QUEUED).control_request is None


def test_details_can_be_filled_in(jobs: JobRepository, make_job: MakeJob) -> None:
    job = jobs.add(make_job())
    jobs.set_details(job.id, title="Example", duration_s=1830.0, metadata={"id": "x"})
    jobs.set_final_path(job.id, "/library/example.mkv")
    stored = jobs.get(job.id)
    assert (stored.title, stored.duration_s, stored.metadata) == ("Example", 1830.0, {"id": "x"})
    assert stored.final_path == "/library/example.mkv"


def test_unknown_fields_never_reach_sql(jobs: JobRepository, make_job: MakeJob) -> None:
    job = jobs.add(make_job())
    bad: dict[str, Any] = {"state = 'completed' --": 1}
    with pytest.raises(TypeError, match="unknown fields"):
        jobs.set_details(job.id, **bad)
    with pytest.raises(TypeError, match="unknown fields"):
        move(jobs, job, JobState.CANCELLED, **bad)


def test_missing_rows(jobs: JobRepository, archive: ArchiveRepository) -> None:
    with pytest.raises(NotFound):
        jobs.get("nope")
    with pytest.raises(NotFound):
        jobs.set_stage("nope", Stage.MERGE)
    with pytest.raises(NotFound):
        archive.get("nope")


def test_an_archive_item_survives_a_round_trip(
    jobs: JobRepository, archive: ArchiveRepository, make_job: MakeJob, make_item: MakeItem
) -> None:
    job = jobs.add(make_job())
    item = make_item(
        job_id=job.id,
        upload_date=date(2026, 1, 15),
        loudness=Loudness(
            status="applied",
            preset=LoudnessPreset.R128,
            target_i=-23,
            input_i=-17.4,
            mode="linear",
        ),
    )
    archive.add(item)
    assert archive.get(item.id) == item
    assert (
        archive.find(item.video_id, item.format_key, item.container, item.loudness_preset) == item
    )
    assert archive.find(item.video_id, FormatKey.BEST, Container.MKV, LoudnessPreset.OFF) is None

    archive.set_vault(item.id, VaultStatus.WRITTEN, "Study Vault/x.md")
    archive.set_missing(item.id, NOW)
    changed = archive.get(item.id)
    assert (changed.vault_status, changed.vault_rel_path) == (
        VaultStatus.WRITTEN,
        "Study Vault/x.md",
    )
    assert changed.missing_since == NOW

    with pytest.raises(DuplicateArchiveItem):
        archive.add(make_item(job_id=job.id))


def test_archive_search(
    jobs: JobRepository, archive: ArchiveRepository, make_job: MakeJob, make_item: MakeItem
) -> None:
    def add(number: int, **values: object) -> str:
        video_id = f"video{number:06d}"
        job = jobs.add(make_job(video_id=video_id))
        completed = NOW + timedelta(seconds=number)
        item = make_item(job_id=job.id, video_id=video_id, completed_at=completed, **values)
        archive.add(item)
        return item.id

    first = add(1, title="Linear algebra 100%", channel="MIT")
    second = add(2, title="Logic_design", channel="MIT", format_key=FormatKey.V720)
    third = add(3, title="Logic design", channel="Лекции", rights_basis=RightsBasis.OWN_UPLOAD)

    def found(**query: Any) -> list[str]:
        return [item.id for item in archive.search(ArchiveQuery(**query))]

    assert found() == [third, second, first]
    assert found(text="mit LINEAR") == [first]
    assert found(text="%") == [first]
    assert found(text="лекции LOGIC") == [third], "also ignores case outside English"
    assert found(text="c_d") == [second]
    assert found(text="video000003") == [third]
    assert found(text="' OR 1=1 --") == []
    assert found(rights_basis=RightsBasis.OWN_UPLOAD) == [third]
    assert found(format_key=FormatKey.V720) == [second]
    assert found(limit=1, offset=1) == [second]
    assert archive.count() == 3
    assert archive.count(ArchiveQuery(text="logic", limit=1)) == 2


def test_the_archive_commit_is_all_or_nothing(
    db: Database,
    jobs: JobRepository,
    archive: ArchiveRepository,
    make_job: MakeJob,
    make_item: MakeItem,
    new_id: Callable[[], str],
) -> None:
    outbox = OutboxRepository(db, lambda: NOW)
    job = jobs.add(make_job(rights_basis=CC, state=JobState.QUEUED))
    move(jobs, job, JobState.RUNNING)
    item = make_item(job_id=job.id)
    entry = OutboxEntry(
        id=new_id(),
        archive_item_id=item.id,
        run_id=f"tubevault-{item.id}",
        payload={"input": {"title": "x"}},
        created_at=NOW,
        updated_at=NOW,
    )

    def commit(outbox_entry: OutboxEntry) -> None:
        with db.transaction():
            archive.add(item)
            move(jobs, job, JobState.COMPLETED)
            outbox.add(outbox_entry)

    broken = entry.model_copy(update={"archive_item_id": new_id()})
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        commit(broken)
    assert archive.count() == 0
    assert jobs.get(job.id).state is JobState.RUNNING

    commit(entry)
    assert archive.count() == 1
    assert jobs.get(job.id).state is JobState.COMPLETED
    assert outbox.in_state(OutboxState.PENDING) == [entry]

    outbox.update(entry.id, OutboxState.ACCEPTED, attempts=1, http_status=202)
    stored = outbox.get(entry.id)
    assert (stored.state, stored.attempts, stored.run_id) == (
        OutboxState.ACCEPTED,
        1,
        entry.run_id,
    )
