"""SQLite connections, transactions and migrations."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path


class DatabaseError(Exception):
    """A storage failure. The database file is never deleted or recreated because of one."""


class DatabaseTooNew(DatabaseError):
    def __init__(self, found: int, supported: int) -> None:
        super().__init__(
            f"This database uses version {found}, but this app supports up to {supported}. "
            "Update the app to open it."
        )
        self.found = found
        self.supported = supported


@dataclass(frozen=True)
class Migration:
    version: int
    sql: str


def load_migrations() -> tuple[Migration, ...]:
    folder = resources.files("tubevault.infra") / "migrations"
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    return tuple(
        Migration(int(f.name.split("_", 1)[0]), f.read_text(encoding="utf-8")) for f in files
    )


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Database:
    """Hands each thread its own connection. Call migrate() once before using it."""

    def __init__(
        self,
        path: Path,
        *,
        migrations: Sequence[Migration] | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._path = path
        self._migrations = tuple(load_migrations() if migrations is None else migrations)
        self._now = now
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[sqlite3.Connection] = []

    @property
    def path(self) -> Path:
        return self._path

    def connection(self) -> sqlite3.Connection:
        existing: sqlite3.Connection | None = getattr(self._local, "connection", None)
        if existing is not None:
            return existing
        with _translate_errors():
            # check_same_thread is off only so close() can close every thread's connection.
            connection = sqlite3.connect(self._path, isolation_level=None, check_same_thread=False)
            try:
                connection.row_factory = sqlite3.Row
                connection.create_function("folded", 1, _folded, deterministic=True)
                connection.execute("PRAGMA busy_timeout=5000")
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute("PRAGMA journal_mode=WAL")
            except BaseException:
                connection.close()
                raise
        with self._lock:
            self._connections.append(connection)
        self._local.connection = connection
        return connection

    def query(self, sql: str, params: Sequence[object] = ()) -> list[sqlite3.Row]:
        """Run a read and return every row."""
        with _translate_errors():
            return self.connection().execute(sql, tuple(params)).fetchall()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit on success and roll back on error. A nested call joins the outer transaction."""
        connection = self.connection()
        if connection.in_transaction:
            yield connection
            return
        with _translate_errors():
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def migrate(self) -> list[Path]:
        """Bring the schema up to date and return the backups made on the way."""
        self._refuse_newer()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        backups: list[Path] = []
        for migration in self._migrations:
            current = self._version(self.connection())
            if migration.version <= current:
                continue
            if current > 0:
                backups.append(self._back_up(current))
            self._apply(migration)
        return backups

    def release_thread(self) -> None:
        """Close this thread's connection. A thread that is about to end should call this."""
        connection: sqlite3.Connection | None = getattr(self._local, "connection", None)
        if connection is None:
            return
        self._local.connection = None
        with self._lock:
            if connection in self._connections:
                self._connections.remove(connection)
        connection.close()

    def close(self) -> None:
        """Close every connection. Only call this once the worker threads have stopped."""
        with self._lock:
            connections, self._connections = self._connections, []
        for connection in connections:
            connection.close()
        self._local = threading.local()

    def _refuse_newer(self) -> None:
        """Check the version read-only first, so a newer database is not touched at all."""
        if not self._path.exists():
            return
        supported = max((m.version for m in self._migrations), default=0)
        uri = f"{self._path.absolute().as_uri()}?mode=ro"
        with _translate_errors(), closing(sqlite3.connect(uri, uri=True)) as connection:
            found = self._version(connection)
        if found > supported:
            raise DatabaseTooNew(found, supported)

    def _apply(self, migration: Migration) -> None:
        with self.transaction() as connection:
            if self._version(connection) >= migration.version:
                return  # Another process applied it while this one waited for the lock.
            for statement in _statements(migration.sql):
                connection.execute(statement)
            if self._version(connection) != migration.version:
                raise DatabaseError(f"migration {migration.version} did not set user_version")

    def _back_up(self, version: int) -> Path:
        stamp = self._now().astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        target = self._path.with_name(f"{self._path.name}.v{version}-{stamp}.bak")
        with _translate_errors(), closing(sqlite3.connect(target)) as copy:
            self.connection().backup(copy)
        return target

    @staticmethod
    def _version(connection: sqlite3.Connection) -> int:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


@contextmanager
def _translate_errors() -> Iterator[None]:
    """Turn sqlite3 errors into DatabaseError. Constraint errors pass through for callers."""
    try:
        yield
    except sqlite3.IntegrityError:
        raise
    except sqlite3.Error as exc:
        raise DatabaseError(str(exc)) from exc


def _folded(text: str | None) -> str | None:
    """SQLite itself only knows upper and lower case for English letters."""
    return None if text is None else text.casefold()


def _statements(script: str) -> Iterator[str]:
    """Split a script. executescript() would commit first and make the migration non-atomic."""
    pending = ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise DatabaseError("migration ends with an incomplete statement")
