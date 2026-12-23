from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from tubevault.infra.db import Database, DatabaseError, DatabaseTooNew, Migration, load_migrations

INSERT_JOB = (
    "INSERT INTO jobs (id, video_id, canonical_url, format_key, container, loudness_preset, "
    "state, queue_pos, created_at, updated_at, rights_basis, rights_evidence) "
    "VALUES (?, 'AAAAAAAAAAA', 'u', 'v1080', 'mkv', 'r128', ?, 1, 't', 't', ?, ?)"
)
V2 = Migration(2, "CREATE TABLE extra (id INTEGER);\nPRAGMA user_version = 2;\n")


def version(path: Path) -> int:
    with closing(sqlite3.connect(path)) as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def test_first_migration_creates_the_schema(db: Database) -> None:
    names = {row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"batches", "jobs", "archive_items", "job_events", "sim_outbox"} <= names
    assert version(db.path) == 1


def test_connection_settings(db: Database) -> None:
    values = {
        name: db.query(f"PRAGMA {name}")[0][0]
        for name in ("foreign_keys", "journal_mode", "busy_timeout")
    }
    assert values == {"foreign_keys": 1, "journal_mode": "wal", "busy_timeout": 5000}


@pytest.mark.parametrize("state", ["queued", "running", "completed"])
def test_database_rejects_a_job_without_a_rights_basis(db: Database, state: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), db.transaction() as connection:
        connection.execute(INSERT_JOB, ("a", state, None, None))


@pytest.mark.parametrize("evidence", [None, "", "   "])
def test_database_rejects_public_domain_without_a_reason(
    db: Database, evidence: str | None
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"), db.transaction() as connection:
        connection.execute(INSERT_JOB, ("a", "queued", "public_domain", evidence))


def test_migrating_again_changes_nothing(db: Database) -> None:
    assert db.migrate() == []


def test_an_upgrade_backs_up_the_old_database_first(db: Database) -> None:
    with db.transaction() as connection:
        connection.execute(INSERT_JOB, ("keep", "probing", None, None))
    upgraded = Database(db.path, migrations=[*load_migrations(), V2])
    (backup,) = upgraded.migrate()
    upgraded.close()
    assert (version(backup), version(db.path)) == (1, 2)
    with closing(sqlite3.connect(backup)) as copy:
        assert copy.execute("SELECT id FROM jobs").fetchall() == [("keep",)]


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE extra (id INTEGER);\nCREATE TABLE jobs (id TEXT);\nPRAGMA user_version = 2;",
        "CREATE TABLE extra (id INTEGER);",
        "CREATE TABLE extra (id INTEGER);\nPRAGMA user_version = 2",
    ],
    ids=["fails-midway", "forgets-version", "incomplete"],
)
def test_a_broken_migration_leaves_the_old_schema(db: Database, sql: str) -> None:
    broken = Database(db.path, migrations=[*load_migrations(), Migration(2, sql)])
    with pytest.raises(DatabaseError):
        broken.migrate()
    broken.close()
    assert version(db.path) == 1
    assert db.query("SELECT name FROM sqlite_master WHERE name = 'extra'") == []


def test_a_newer_database_is_refused_and_untouched(tmp_path: Path) -> None:
    path = tmp_path / "new.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA user_version = 99")
    before = path.read_bytes()
    with pytest.raises(DatabaseTooNew, match="Update the app"):
        Database(path).migrate()
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]


def test_a_corrupt_file_is_reported_and_kept(tmp_path: Path) -> None:
    path = tmp_path / "bad.db"
    path.write_bytes(b"this is not a database" * 100)
    before = path.read_bytes()
    with pytest.raises(DatabaseError):
        Database(path).migrate()
    assert path.read_bytes() == before


def test_an_error_rolls_back_the_whole_transaction(db: Database) -> None:
    def add_then_fail() -> None:
        with db.transaction() as connection:
            connection.execute(INSERT_JOB, ("a", "probing", None, None))
            with db.transaction() as inner:
                inner.execute("INSERT INTO nowhere VALUES (1)")

    with pytest.raises(DatabaseError, match="nowhere"):
        add_then_fail()
    assert db.query("SELECT * FROM jobs") == []


def test_each_thread_gets_its_own_connection(db: Database) -> None:
    seen: list[sqlite3.Connection] = []
    thread = threading.Thread(target=lambda: seen.append(db.connection()))
    thread.start()
    thread.join()
    assert seen[0] is not db.connection()
    assert db.connection() is db.connection()


def test_data_is_still_there_after_a_restart(db: Database) -> None:
    with db.transaction() as connection:
        connection.execute(INSERT_JOB, ("keep", "probing", None, None))
    db.close()
    reopened = Database(db.path)
    assert reopened.migrate() == []
    assert [row["id"] for row in reopened.query("SELECT id FROM jobs")] == ["keep"]
    reopened.close()
