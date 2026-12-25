# TubeVault architecture

A map of the program as it is built today, for someone who has to maintain it.
`docs/SPEC.md` says what the program must do and `docs/GATE.md` lists the deliberate
differences from it. This file only describes what is in `src/tubevault`.

## Purpose

TubeVault saves YouTube videos the user is allowed to keep (own uploads, Creative Commons,
declared public domain) into a library folder. It has a command line (Typer) and a window
(PySide6). Both drive the same engine. The engine runs `yt-dlp`, `ffmpeg`, `ffprobe` and Deno
as separate programs, keeps its state in one SQLite file, and writes a Markdown study note
and a line in `archive.jsonl` for every saved video.

## Layers

Each package may import only the packages to its right in this chain, plus itself:

```text
cli, gui  ->  engine  ->  export  ->  infra  ->  domain
```

| Package | What it holds | May import |
|---|---|---|
| `domain/` | Models (`models.py`), state machine (`states.py`), rights rules (`rights.py`), URL parsing (`urls.py`), format presets, error codes and policies (`errors.py`), error classifier (`classifier.py`), settings model. No I/O. | Nothing from TubeVault |
| `infra/` | Everything that touches the outside: `Database` and the repositories (all SQL), `SubprocessRunner`, `YtDlpClient`, `FfmpegClient`, `BinaryResolver`, `FileStore`, `SettingsStore`, `EngineLock`, `SecretStore`, `SimClient`, `ThumbnailCache`, `YtDlpUpdater`, logs. | `domain` |
| `export/` | `jsonl.py` (`archive.jsonl`) and `vault.py` (Study Vault notes). | `domain`, and `infra.files` for `write_atomic` and `VAULT_NAME` |
| `engine/` | `Service` (the facade), `Scheduler`, `Pipeline`, `Outcomes`, `Archiver`, `Recovery`, `Ledger`, `QueueGate`, `HealthMonitor`, `OutboxWorker`, `Shelf`, `EventBus`. | `domain`, `infra`, `export` |
| `cli/` | Typer commands, text and JSON output, exit codes. | `domain`, `engine` |
| `gui/` | Widgets, pages, view models, the Qt bridge. | `domain`, `engine` |

`tests/unit/test_import_boundaries.py` reads every import with `ast` and fails on: any I/O
module or other TubeVault package in `domain`; `engine`, `cli`, `gui`, PySide6 or Typer in
`infra`; `cli`, `gui`, PySide6 or Typer in `engine`; `engine`, `cli`, `gui`, `subprocess` or
`psutil` in `export`; `infra` or `sqlite3` in `cli` and `gui`; and `yt_dlp` anywhere.

The command line and the window use only four engine modules: `engine.service`,
`engine.results` (`Refused`, `AddResult`, ...), `engine.events` and `engine.startup`. This is
a convention; the test does not check it. Types from `infra` that they need (for example
`BinaryHealth`, `LogFollower`, `UpdateResult`) are re-exported by `engine.service`.

## Main parts

```text
 cli/main.py  build() -> adding, running, queue, library, doctor, sim     gui/app.py  run()
      |  Session (cli/session.py)                    MainWindow, pages, view models (gui/)
      |                                              Tasks pool + EngineBridge (gui/tasks.py)
      +------------------+        engine.startup.open_service()        +---------+
                         v                                             v
                 engine.service.Service  <---- events ----  EventBus (engine/events.py)
                   |        |        |
        Scheduler (tick)   Shelf   LiveSettings, HealthMonitor, DiskMeter, EngineLock
          |      |      \
     Pipeline  Outcomes  OutboxWorker (Sim)      Recovery (runs when the lock is taken)
       |   \       \
       |  Archiver  Ledger  -->  JobRepository, ArchiveRepository, OutboxRepository
       v      \                         |
 YtDlpClient   export.jsonl,         Database (SQLite, one connection per thread)
 FfmpegClient  export.vault
       |
 ProcessRunner -> yt-dlp, ffmpeg, ffprobe (child processes)      FileStore -> library folder
```

`Service.__init__` builds all of this. Tests replace the outside world through its
arguments: `runner` (a `ProcessRunner`), `runtime` (a `Runtime`: clock, sleep, free disk
space, new IDs, how threads are started), `which`, `thumbnails`, `secrets`, `sim_transport`.

## The life of one download

1. The link arrives at `Service.add_url` (from `cli/adding.py` or `gui/addbar.py`).
   `_parse` calls `domain.urls.parse_url`; a bad link raises `Refused`.
2. `Service._add` asks `_find_existing` whether the video is already archived or queued.
   If not, `JobRepository.add` inserts the job in state `probing`, `Ledger.announce`
   publishes `JobChanged`, and `Scheduler.wake` asks for a look at the queue.
3. `Scheduler.tick` runs every 0.5 s (`TICK_S`). With its lock held it reloads the
   settings, applies pause and cancel requests left by other processes
   (`_apply_control_requests`), watches running jobs (`_watch`), then `_start_work`.
4. `_start_probe` starts a worker that runs `Pipeline.probe` (`YtDlpClient.probe`). When it
   ends, `Scheduler._settle` calls `Outcomes.probed`, which stores the details and asks
   `domain.rights.decide_rights`. The job becomes `queued`, or `needs_review` until the
   user answers through `Service.set_rights`.
5. `_start_downloads` starts queued jobs in queue order, limited by `max_concurrent`,
   `job_gap_seconds` and free disk space (`_room_problem`). `Ledger.move` sets `running`
   and a worker thread named `job-<id>` runs `Scheduler._work` -> `Pipeline.run`.
6. `_JobRun.all_stages` works in the staging folder `<library>/.staging/<job id>/`:
   `_download` (`YtDlpClient.download`, progress through `ProgressTracker` and
   `JobProgressed` events), `_normalize` (`FfmpegClient.inspect`, `measure`, `normalize`),
   `_verify` (ffprobe again and `sha256_file`). After each stage `checkpoint.save` writes
   `checkpoint.json`, so a resumed job skips what is already done.
7. `_finalize` calls `ActiveJob.begin_saving` (from here the job can no longer be
   interrupted), then `Archiver.move`: it saves the target path in `jobs.final_path`
   first and then moves the file with `FileStore.move_into_place`. `Archiver.commit`
   adds the archive row, sets the job `completed` and adds the Sim outbox entry in one
   transaction.
8. `Archiver._after_commit` appends to `archive.jsonl` (`export.jsonl.append`), writes
   the note (`Archiver.write_note` -> `export.vault`), deletes the staging folder and
   publishes `ArchiveChanged`. A failure here is recorded as a warning; the video stays
   saved and `Service.rebuild_exports` can repair the exports.
9. Back in `Scheduler._settle`, `Ledger.announce` publishes the final `JobChanged`.

If the process dies anywhere in between, `Recovery.run` repairs it the next time a process
takes the engine lock (`Service.acquire`): it stops left-over child processes, finishes a
commit whose file was already moved, and puts interrupted jobs back in the queue.

## Threads and processes

| Thread | Started by | Owns |
|---|---|---|
| Scheduler | `Service.start()` (the window). The command `run` has no such thread: `cli/running.py` calls `Service.tick()` and `Service.standstill()` in a loop on the main thread. | The queue: `Scheduler._active`, `QueueGate`, when jobs start |
| Worker `job-<id>` | `Runtime.start_worker`, one per probing or running job | One `ActiveJob` and its child process |
| Helpers `health`, `sim-outbox`, `stop-<id>` | `Runtime.start_helper` | A tool check, a Sim send, stopping one process tree |
| Two readers per child process | `infra/process.py` (`_start_reader`) | stdout and stderr of that process |
| Qt UI thread | `gui/app.py` | Every widget and view model |
| `gui` pool, 4 threads | `Tasks` in `gui/tasks.py` | One `Service` call each |

Rules that hold the design together:

- `Scheduler._active` and the `QueueGate` are changed only while holding `Scheduler._lock`.
  A worker never writes its own result: it hands it to `Scheduler._settle`, which takes the
  lock. Three plain flags (`_look`, `_reserved`, `_checking_health`) are also set without it.
- `Database` gives each thread its own SQLite connection (WAL, foreign keys on, busy
  timeout 5 s). A thread that ends calls `Database.release_thread()`.
- `EventBus.publish` calls listeners on the thread that published, often with the
  scheduler lock held, so a listener must return quickly. The two existing listeners only
  pass the event on: a queue in `cli/running.py`, a queued signal in `EngineBridge`.
- Pages and view models hand `Service` calls to `Tasks.run(work, ok)`. It runs `work` on the
  pool and delivers the result to the UI thread through a queued signal. The exception is
  `service.start()` in `gui/app.py`, called once on the UI thread before the window shows.
- `EngineBridge` subscribes to the engine and re-emits each event on the UI thread through
  a queued signal. `QueueVM` repaints cards at most every 250 ms (`REPAINT_MS`) and reads the
  whole queue again every 2 s (`REFRESH_MS`) to see what other processes did.
- Only one process runs the queue. It holds `EngineLock` on `engine.lock`. Any other
  process can still read and add jobs; for pause and cancel it writes
  `jobs.control_request` (`JobRepository.request_control`) and the lock holder acts on it
  in its next tick. `Service.start()` returns `False` in a process that did not get the lock.
- A second window is not opened: `gui/app.py` sends "focus" to the first one over a local
  socket and exits.
- On close, `MainWindow.shutdown` stops the bridge, timers and `Tasks`, then
  `Service.close` interrupts running jobs so that they continue at the next start.

## Where data lives

`infra/paths.py` (`AppPaths.for_user`, using platformdirs) decides the application folders:

| What | Where |
|---|---|
| Settings | `<config>/settings.json` (no secrets; the Sim key is in the OS keychain or `SIM_API_KEY`) |
| Database | `<data>/tubevault.db`, backups `tubevault.db.v<N>-<stamp>.bak` next to it |
| Engine lock | `<data>/engine.lock` |
| App-managed yt-dlp | `<data>/bin/` |
| Thumbnails, tool working folder | `<cache>/thumbnails/`, `<cache>/` |
| Logs | `<log>/tubevault.log`, `<log>/jobs/<job id>.log`, `<log>/playlists.log` |
| Library (default `~/Videos/TubeVault`) | media files in channel folders, `archive.jsonl`, `Study Vault/`, `.staging/<job id>/` |

Tables: `batches`, `jobs`, `job_events`, `archive_items`, `sim_outbox`
(`infra/migrations/0001_initial.sql`). All SQL is in `infra/repositories.py` and
`infra/db.py`. A job changes state only through `JobRepository.transition`, which checks
`domain.states.transition` and writes the matching `job_events` row in the same transaction.

Versions: the schema number is SQLite's `PRAGMA user_version`. `Database.migrate` applies
each `NNNN_*.sql` file in its own transaction and copies the database file first when it
upgrades existing data. A database newer than the program raises `DatabaseTooNew` before
anything is written. `settings.json` has no version number: `domain/settings.py` ignores
keys it does not know, and `SettingsStore.load` renames a file it cannot validate to
`settings.json.bad` and uses the defaults.

## How errors travel

A failed download:

1. A tool exits badly. `infra/tools.py` raises `ToolFailed`; `domain.classifier.classify`
   has turned the output into an `ErrorCode`.
2. `Pipeline._guard` turns `ToolFailed` and `OSError` into `JobFailed(code, detail)`. It
   looks first at whether the user interrupted the job, then at free disk space.
3. `Outcomes.failed` looks up `domain.errors.POLICIES[code]` (action, message, retry
   delays) and retries, pauses, holds the queue or fails the job.
4. `Ledger.move` stores the state with `error_code` and `error_detail`, writes a job event
   and publishes `JobChanged`.
5. The command line prints `cli/text.py` `problem(job)` and maps the code to an exit code
   in `cli/exits.py`. The window shows `gui/present.py` `stage_line(job)` and the fix
   buttons from `present.buttons`.

A request the engine will not carry out raises `engine.results.Refused` with a message that
is safe to show. `cli/main.py` prints it (exit code from `exits.refusal_code`); in the
window `Tasks.report` sends it to the toast. Any other exception is logged to
`tubevault.log` and shown as an unexpected error. A database failure inside the queue stops
it (`Scheduler._stop_queue`, queue state `STOPPED`); the database is never recreated.

## How to add things

A new command:

1. Put the behaviour in `Service` (or a class it owns) and raise `Refused` for what the
   user did wrong. Test it in `tests/engine` with the `world` fixture.
2. Write the command function in the fitting `cli/` module and add it to that module's
   `register(app)`. A new module must also be listed in `build()` in `cli/main.py`.
3. Get the service from `context.obj` (a `Session`). Print results with `session.say`,
   notes with `session.note`, JSON through a model in `cli/schema.py`. Return an `ExitCode`.
4. Test it in `tests/cli` with the `cli` fixture (`tests/fakes/terminal.py`).

A new page in the window:

1. Write a `QWidget` in `gui/pages/` that takes `service` and `tasks`. Call the service
   only through `tasks.run(...)`. Put wording that depends on job state in `gui/present.py`.
2. Add it to `gui/main_window.py` (create it and add it to the `self.pages` loop) and add
   its sidebar entry to `PAGES` in `gui/chrome.py` at the same position.
3. To react to engine events, handle them in `MainWindow._on_event` or in a view model.
4. Test it in `tests/gui`; those tests set `QT_QPA_PLATFORM=offscreen` and use
   `InlineTasks`, so no window appears and nothing waits on threads.

A new database column: add `infra/migrations/0002_<name>.sql` ending in
`PRAGMA user_version = 2;`, the field on the model in `domain/models.py` (models forbid
unknown fields), and, if it changes with the job state, its name in `JobChanges` in
`infra/repositories.py`.

## Tests and checks

- `tests/unit`: `domain` and the import boundaries. `tests/infra`: adapters against real
  SQLite and temporary folders. `tests/engine`: the whole engine through `Service` on a
  simulated computer. `tests/cli`, `tests/gui`: the two front ends. `tests/live`: one test
  against real YouTube, skipped unless `TUBEVAULT_LIVE=1`.
- `tests/fakes/world.py` (`World`) is the main seam: a fake clock (`advance`), fake free
  disk space (`free`), fake programs (`FakeTools` in `tests/fakes/tools.py`), and workers
  that run on the test's own thread when the test calls `tick()`, so nothing depends on
  timing. `tests/conftest.py` blocks all network use.
- Run from the repository root:

```text
uv run ruff check .
uv run mypy
uv run pytest
```

CI (`.github/workflows/ci.yml`) runs the same three, with coverage limits on the non-GUI
tests and the GUI tests as a separate step.
