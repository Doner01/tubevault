"""Typed access to each table. SQL lives here and nowhere else."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import date, datetime
from enum import Enum
from typing import Any, Final, TypedDict, Unpack

from pydantic import BaseModel

from tubevault.domain.models import (
    ArchiveItem,
    ArchiveQuery,
    Batch,
    Container,
    ControlRequest,
    EventLevel,
    FormatKey,
    Job,
    JobEvent,
    JobFilter,
    JobState,
    LoudnessPreset,
    OutboxEntry,
    OutboxState,
    Progress,
    RightsBasis,
    Stage,
    VaultStatus,
    to_iso,
)
from tubevault.domain.states import FINAL_STATES, INACTIVE_STATES, transition

from .db import Database

Clock = Callable[[], datetime]

# Model fields stored as JSON, and the columns that hold them.
_JSON_COLUMNS: Final[Mapping[str, str]] = {
    "metadata": "metadata_json",
    "progress": "progress_json",
    "loudness": "loudness_json",
    "payload": "payload_json",
}
_JSON_FIELDS: Final[Mapping[str, str]] = {column: field for field, column in _JSON_COLUMNS.items()}


class NotFound(LookupError):
    """No row has that ID."""


class DuplicateJob(Exception):
    """An unfinished job already covers this video, format, container and loudness."""


class DuplicateArchiveItem(Exception):
    """This video is already archived in this form, or the file path is taken."""


class JobDetails(TypedDict, total=False):
    """What a metadata probe can fill in."""

    title: str | None
    channel: str | None
    channel_id: str | None
    duration_s: float | None
    upload_date: date | None
    thumbnail_path: str | None
    metadata: dict[str, Any] | None
    license_raw: str | None


class JobChanges(TypedDict, total=False):
    """Fields that may change together with a job's state."""

    rights_basis: RightsBasis | None
    rights_evidence: str | None
    rights_confirmed_at: datetime | None
    format_key: FormatKey
    container: Container
    stage: Stage | None
    progress: Progress | None
    attempt: int
    next_attempt_at: datetime | None
    error_code: str | None
    error_detail: str | None
    worker_pid: int | None
    worker_started_at: float | None
    final_path: str | None
    loudness_preset: LoudnessPreset


class OutboxChanges(TypedDict, total=False):
    attempts: int
    next_attempt_at: datetime | None
    http_status: int | None
    last_error: str | None


def _encode(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return to_iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    return value


def _columns(values: Mapping[str, object]) -> dict[str, object]:
    return {_JSON_COLUMNS.get(name, name): _encode(value) for name, value in values.items()}


def _insert(connection: sqlite3.Connection, table: str, model: BaseModel) -> None:
    row = _columns({name: getattr(model, name) for name in type(model).model_fields})
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    connection.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(row.values()))


def _update(
    connection: sqlite3.Connection, table: str, row_id: str, values: Mapping[str, object]
) -> None:
    row = _columns(values)
    assignments = ", ".join(f"{name} = ?" for name in row)
    cursor = connection.execute(
        f"UPDATE {table} SET {assignments} WHERE id = ?", (*row.values(), row_id)
    )
    if cursor.rowcount != 1:
        raise NotFound(row_id)


def _load[M: BaseModel](model: type[M], row: sqlite3.Row) -> M:
    values: dict[str, Any] = {}
    for column in row.keys():  # noqa: SIM118 - iterating a Row yields values, not names
        field = _JSON_FIELDS.get(column)
        value = row[column]
        values[field or column] = json.loads(value) if field and value is not None else value
    return model.model_validate(values)


def _first[M: BaseModel](
    db: Database, model: type[M], sql: str, params: Sequence[object]
) -> M | None:
    rows = db.query(sql, params)
    return _load(model, rows[0]) if rows else None


def _get[M: BaseModel](db: Database, model: type[M], table: str, row_id: str) -> M:
    row = _first(db, model, f"SELECT * FROM {table} WHERE id = ?", (row_id,))
    if row is None:
        raise NotFound(row_id)
    return row


def _check_names(changes: Mapping[str, object], allowed: type) -> None:
    """Field names become column names, so never let an unlisted one through."""
    unknown = changes.keys() - allowed.__annotations__.keys()
    if unknown:
        raise TypeError(f"unknown fields: {', '.join(sorted(unknown))}")


class BatchRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, batch: Batch) -> None:
        with self._db.transaction() as connection:
            _insert(connection, "batches", batch)

    def get(self, batch_id: str) -> Batch:
        return _get(self._db, Batch, "batches", batch_id)


class JobRepository:
    def __init__(self, db: Database, now: Clock) -> None:
        self._db = db
        self._now = now

    def add(self, job: Job) -> Job:
        """Store a new job at the end of the queue; its own queue_pos is ignored."""
        with self._db.transaction() as connection:
            position = connection.execute(
                "SELECT coalesce(max(queue_pos), 0) + 1 FROM jobs"
            ).fetchone()[0]
            placed = job.model_copy(update={"queue_pos": position})
            try:
                _insert(connection, "jobs", placed)
            except sqlite3.IntegrityError as exc:
                raise _job_conflict(exc) from exc
            self._record(connection, job.id, EventLevel.INFO, "ADDED", "Added")
        return placed

    def get(self, job_id: str) -> Job:
        return _get(self._db, Job, "jobs", job_id)

    def list_jobs(self, flt: JobFilter | None = None) -> list[Job]:
        flt = flt or JobFilter()
        clauses: list[str] = []
        params: list[str] = []
        if flt.states is not None:
            clauses.append(f"state IN ({', '.join('?' for _ in flt.states)})")
            params.extend(flt.states)
        if flt.batch_id is not None:
            clauses.append("batch_id = ?")
            params.append(flt.batch_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._db.query(f"SELECT * FROM jobs {where} ORDER BY queue_pos", params)
        return [_load(Job, row) for row in rows]

    def find_active(
        self, video_id: str, format_key: FormatKey, container: Container, loudness: LoudnessPreset
    ) -> Job | None:
        """The unfinished job that would block adding this combination again."""
        inactive = sorted(INACTIVE_STATES)
        marks = ", ".join("?" for _ in inactive)
        return _first(
            self._db,
            Job,
            "SELECT * FROM jobs WHERE video_id = ? AND format_key = ? AND container = ? "
            f"AND loudness_preset = ? AND state NOT IN ({marks})",
            (video_id, format_key, container, loudness, *inactive),
        )

    def transition(
        self,
        job_id: str,
        target: JobState,
        *,
        code: str,
        message: str,
        level: EventLevel = EventLevel.INFO,
        crash_recovery: bool = False,
        **changes: Unpack[JobChanges],
    ) -> Job:
        """Change state and write the matching event in one transaction."""
        _check_names(changes, JobChanges)
        with self._db.transaction() as connection:
            job = self.get(job_id)
            has_rights = changes.get("rights_basis", job.rights_basis) is not None
            state = transition(
                job.state, target, has_rights=has_rights, crash_recovery=crash_recovery
            )
            values = {**_side_effects(job, state), **changes}
            values |= {"state": state, "updated_at": self._now()}
            try:
                _update(connection, "jobs", job_id, values)
            except sqlite3.IntegrityError as exc:
                raise _job_conflict(exc) from exc
            self._record(connection, job_id, level, code, message)
            return self.get(job_id)

    def set_details(self, job_id: str, **details: Unpack[JobDetails]) -> None:
        _check_names(details, JobDetails)
        self._touch(job_id, details)

    def set_stage(self, job_id: str, stage: Stage) -> None:
        self._touch(job_id, {"stage": stage, "progress": None})

    def set_progress(self, job_id: str, progress: Progress) -> None:
        self._touch(job_id, {"progress": progress})

    def set_final_path(self, job_id: str, final_path: str) -> None:
        self._touch(job_id, {"final_path": final_path})

    def set_worker(self, job_id: str, pid: int, started_at: float | None) -> None:
        self._touch(job_id, {"worker_pid": pid, "worker_started_at": started_at})

    def set_problem(self, job_id: str, code: str | None, detail: str | None) -> None:
        """Explain why a job is waiting, without changing its state."""
        self._touch(job_id, {"error_code": code, "error_detail": detail})

    def move_before(self, job_id: str, before_id: str | None) -> None:
        """Put a job in front of another one, or at the end of the queue."""
        with self._db.transaction() as connection:
            rows = connection.execute("SELECT id FROM jobs ORDER BY queue_pos").fetchall()
            order = [row[0] for row in rows if row[0] != job_id]
            index = order.index(before_id) if before_id in order else len(order)
            order.insert(index, job_id)
            connection.executemany(
                "UPDATE jobs SET queue_pos = ? WHERE id = ?",
                [(position, each) for position, each in enumerate(order, 1)],
            )

    def request_control(self, job_id: str, request: ControlRequest | None) -> None:
        """Ask the process that holds the engine lock to pause or cancel this job."""
        self._touch(job_id, {"control_request": request})

    def add_event(self, job_id: str, level: EventLevel, code: str, message: str) -> None:
        with self._db.transaction() as connection:
            self._record(connection, job_id, level, code, message)

    def events(self, job_id: str) -> list[JobEvent]:
        rows = self._db.query("SELECT * FROM job_events WHERE job_id = ? ORDER BY id", (job_id,))
        return [_load(JobEvent, row) for row in rows]

    def with_control_request(self) -> list[Job]:
        rows = self._db.query(
            "SELECT * FROM jobs WHERE control_request IS NOT NULL ORDER BY queue_pos"
        )
        return [_load(Job, row) for row in rows]

    def due_retries(self, now: datetime) -> list[Job]:
        rows = self._db.query(
            "SELECT * FROM jobs WHERE state = ? AND coalesce(next_attempt_at, '') <= ? "
            "ORDER BY queue_pos",
            (JobState.RETRY_WAIT, to_iso(now)),
        )
        return [_load(Job, row) for row in rows]

    def next_probe(self, now: datetime) -> Job | None:
        """The first job whose details can be read now."""
        return _first(
            self._db,
            Job,
            "SELECT * FROM jobs WHERE state = ? AND coalesce(next_attempt_at, '') <= ? "
            "ORDER BY queue_pos LIMIT 1",
            (JobState.PROBING, to_iso(now)),
        )

    def postpone_probe(
        self, job_id: str, code: str, message: str, *, until: datetime, attempt: int
    ) -> Job:
        """Try a probe again later. It stays in probing, which has no waiting state of its own."""
        with self._db.transaction() as connection:
            values = {"next_attempt_at": until, "attempt": attempt, "error_code": code}
            self._touch(job_id, values)
            self._record(connection, job_id, EventLevel.WARNING, code, message)
            return self.get(job_id)

    def clear_worker(self, job_id: str) -> None:
        self._touch(job_id, {"worker_pid": None, "worker_started_at": None})

    def last_event_id(self, codes: Collection[str]) -> int:
        """The newest event with any of these codes, written by any process."""
        rows = self._db.query(
            f"SELECT coalesce(max(id), 0) FROM job_events WHERE code IN ({_marks(codes)})",
            tuple(codes),
        )
        return int(rows[0][0])

    def count_by_state(self) -> dict[JobState, int]:
        rows = self._db.query("SELECT state, count(*) FROM jobs GROUP BY state")
        return {JobState(row[0]): row[1] for row in rows}

    def count_events(self, job_id: str, codes: Collection[str], since: Collection[str]) -> int:
        """How often any of these codes was recorded after the last event listed in since."""
        rows = self._db.query(
            f"SELECT count(*) FROM job_events WHERE job_id = ? AND code IN ({_marks(codes)}) "
            "AND id > coalesce((SELECT max(id) FROM job_events WHERE job_id = ? "
            f"AND code IN ({_marks(since)})), 0)",
            (job_id, *codes, job_id, *since),
        )
        return int(rows[0][0])

    def _touch(self, job_id: str, values: Mapping[str, object]) -> None:
        with self._db.transaction() as connection:
            _update(connection, "jobs", job_id, {**values, "updated_at": self._now()})

    def _record(
        self,
        connection: sqlite3.Connection,
        job_id: str,
        level: EventLevel,
        code: str,
        message: str,
    ) -> None:
        connection.execute(
            "INSERT INTO job_events (job_id, ts, level, code, message) VALUES (?, ?, ?, ?, ?)",
            (job_id, to_iso(self._now()), level, code, message),
        )


def _marks(values: Collection[object]) -> str:
    return ", ".join("?" for _ in values)


def _side_effects(job: Job, target: JobState) -> dict[str, object]:
    """Fields that would be stale after a state change. Explicit changes override these."""
    current = job.state
    values: dict[str, object] = {}
    # A request from another process stays until the engine has read it. It ends when this
    # step does what was asked, or when the user resumes or retries, which is the newer wish.
    settled = target in FINAL_STATES or (
        target is JobState.PAUSED and job.control_request is not ControlRequest.CANCEL
    )
    if settled or current in {JobState.PAUSED, JobState.FAILED}:
        values["control_request"] = None
    if current is JobState.RUNNING:
        values |= {"worker_pid": None, "worker_started_at": None}
    if target is not JobState.RETRY_WAIT:
        values["next_attempt_at"] = None
    if target in {JobState.PROBING, JobState.QUEUED, JobState.RUNNING, JobState.COMPLETED}:
        values |= {"error_code": None, "error_detail": None}
    if target in {JobState.PROBING, JobState.QUEUED, JobState.COMPLETED, JobState.CANCELLED}:
        values |= {"stage": None, "progress": None}
    if current is JobState.FAILED:
        values["attempt"] = 0
    return values


def _job_conflict(exc: sqlite3.IntegrityError) -> Exception:
    if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE and "jobs.video_id" in str(exc):
        return DuplicateJob("an unfinished job already covers this video and format")
    return exc


class ArchiveRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, item: ArchiveItem) -> None:
        with self._db.transaction() as connection:
            try:
                _insert(connection, "archive_items", item)
            except sqlite3.IntegrityError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise DuplicateArchiveItem(str(exc)) from exc
                raise

    def get(self, item_id: str) -> ArchiveItem:
        return _get(self._db, ArchiveItem, "archive_items", item_id)

    def find(
        self, video_id: str, format_key: FormatKey, container: Container, loudness: LoudnessPreset
    ) -> ArchiveItem | None:
        return _first(
            self._db,
            ArchiveItem,
            "SELECT * FROM archive_items WHERE video_id = ? AND format_key = ? "
            "AND container = ? AND loudness_preset = ?",
            (video_id, format_key, container, loudness),
        )

    def all(self) -> list[ArchiveItem]:
        """Every item, oldest first."""
        rows = self._db.query("SELECT * FROM archive_items ORDER BY completed_at, id")
        return [_load(ArchiveItem, row) for row in rows]

    def ids(self) -> set[str]:
        return {row[0] for row in self._db.query("SELECT id FROM archive_items")}

    def with_vault_status(self, status: VaultStatus) -> list[ArchiveItem]:
        rows = self._db.query(
            "SELECT * FROM archive_items WHERE vault_status = ? ORDER BY completed_at, id",
            (status,),
        )
        return [_load(ArchiveItem, row) for row in rows]

    def has_video(self, video_id: str) -> bool:
        sql = "SELECT 1 FROM archive_items WHERE video_id = ? LIMIT 1"
        return bool(self._db.query(sql, (video_id,)))

    def path_taken(self, rel_path: str) -> bool:
        """Compared without case, because Windows and macOS treat such names as the same."""
        rows = self._db.query("SELECT rel_path FROM archive_items")
        return rel_path.casefold() in {row[0].casefold() for row in rows}

    def note_owner(self, vault_rel_path: str) -> str | None:
        rows = self._db.query(
            "SELECT id FROM archive_items WHERE vault_rel_path = ? COLLATE NOCASE LIMIT 1",
            (vault_rel_path,),
        )
        return rows[0][0] if rows else None

    def search(self, query: ArchiveQuery) -> list[ArchiveItem]:
        """Newest first. Every word must appear in the title or channel, or be the video ID."""
        where, params = _archive_where(query)
        rows = self._db.query(
            f"SELECT * FROM archive_items {where} ORDER BY completed_at DESC, id LIMIT ? OFFSET ?",
            (*params, query.limit, query.offset),
        )
        return [_load(ArchiveItem, row) for row in rows]

    def count(self, query: ArchiveQuery | None = None) -> int:
        where, params = _archive_where(query or ArchiveQuery())
        return int(self._db.query(f"SELECT count(*) FROM archive_items {where}", params)[0][0])

    def set_vault(self, item_id: str, status: VaultStatus, vault_rel_path: str | None) -> None:
        with self._db.transaction() as connection:
            values = {"vault_status": status, "vault_rel_path": vault_rel_path}
            _update(connection, "archive_items", item_id, values)

    def set_location(self, item_id: str, rel_path: str) -> None:
        with self._db.transaction() as connection:
            values = {"rel_path": rel_path, "missing_since": None}
            _update(connection, "archive_items", item_id, values)

    def delete(self, item_id: str) -> None:
        with self._db.transaction() as connection:
            connection.execute("DELETE FROM archive_items WHERE id = ?", (item_id,))

    def set_missing(self, item_id: str, since: datetime | None) -> None:
        with self._db.transaction() as connection:
            _update(connection, "archive_items", item_id, {"missing_since": since})


def _archive_where(query: ArchiveQuery) -> tuple[str, list[str]]:
    clauses: list[str] = []
    params: list[str] = []
    for word in query.text.split():
        clauses.append("(instr(folded(title), ?) OR instr(folded(channel), ?) OR video_id = ?)")
        params += [word.casefold(), word.casefold(), word]
    if query.rights_basis is not None:
        clauses.append("rights_basis = ?")
        params.append(query.rights_basis)
    if query.format_key is not None:
        clauses.append("format_key = ?")
        params.append(query.format_key)
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params


class OutboxRepository:
    """Stores Sim deliveries. The run ID is written once and has no way to be changed."""

    def __init__(self, db: Database, now: Clock) -> None:
        self._db = db
        self._now = now

    def add(self, entry: OutboxEntry) -> None:
        with self._db.transaction() as connection:
            _insert(connection, "sim_outbox", entry)

    def get(self, entry_id: str) -> OutboxEntry:
        return _get(self._db, OutboxEntry, "sim_outbox", entry_id)

    def in_state(self, state: OutboxState) -> list[OutboxEntry]:
        rows = self._db.query(
            "SELECT * FROM sim_outbox WHERE state = ? ORDER BY created_at, id", (state,)
        )
        return [_load(OutboxEntry, row) for row in rows]

    def all(self) -> list[OutboxEntry]:
        """Every delivery, newest first."""
        rows = self._db.query("SELECT * FROM sim_outbox ORDER BY created_at DESC, id DESC")
        return [_load(OutboxEntry, row) for row in rows]

    def due(self, now: datetime) -> list[OutboxEntry]:
        """Pending or accepted deliveries whose next attempt or poll time has arrived."""
        rows = self._db.query(
            "SELECT * FROM sim_outbox WHERE state IN (?, ?) "
            "AND coalesce(next_attempt_at, '') <= ? ORDER BY created_at, id",
            (OutboxState.PENDING, OutboxState.ACCEPTED, to_iso(now)),
        )
        return [_load(OutboxEntry, row) for row in rows]

    def update(self, entry_id: str, state: OutboxState, **changes: Unpack[OutboxChanges]) -> None:
        _check_names(changes, OutboxChanges)
        with self._db.transaction() as connection:
            values = {**changes, "state": state, "updated_at": self._now()}
            _update(connection, "sim_outbox", entry_id, values)
