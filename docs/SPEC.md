# BUILD PROMPT: TubeVault, a local-first YouTube archiver (Python CLI + desktop GUI)

You are a senior Python engineer. Build the application specified here, in phases, with tests. This document is the full specification. MUST, MUST NOT and SHOULD are used in the RFC 2119 sense. If two parts conflict, the order of precedence is: §1 Scope, §8 Failure rules, §4 Contracts, everything else.

## 0. Gate: do this before writing any code

Your first reply MUST contain only these three parts:

1. **File tree.** At most 60 lines, one short comment per file, matching the module boundaries in §3.
2. **Blocking questions.** At most 3. A question is blocking only if every reasonable answer leads to a different schema, a different public interface, or irreversible work, and §2 does not already answer it. For each one, give the default you would use. If there are none, write exactly `No blocking questions.`
3. **Deviations.** Anything in this spec you believe is wrong or impossible, with evidence. If none, write `No deviations.`

If you asked a blocking question, stop and wait. If not, start Phase 1 immediately. Do not ask about naming, colors, library choices or anything listed in §2.

If a mockup image is attached, use it for layout, spacing and visual tone. This document decides behavior. If no image is attached, build from §6.

## 1. Scope

### Goal
A single-user desktop app and CLI that saves permitted YouTube videos to local disk, normalizes their loudness, records them in a searchable archive, and writes a Markdown study note for each one. Everything works without an account or a server. The only network traffic is to YouTube (through yt-dlp), YouTube's thumbnail host, GitHub releases when the user asks for a yt-dlp update check, and Sim if the user turns that hook on.

### Permitted content
Every job needs a rights basis before any media is downloaded:

| `rights_basis` | How it is established |
|---|---|
| `own_upload` | The video's `channel_id` is in the user's `own_channel_ids` setting. Adding a channel requires a one-time confirmation that the user controls it. |
| `creative_commons` | yt-dlp's `license` field contains `Creative Commons`, case-insensitive. Set automatically. |
| `public_domain` | The user declares it for that video and enters a non-empty reason or source. YouTube offers only two license types, Standard and CC BY ([YouTube Help](https://support.google.com/youtube/answer/2797468?hl=en)), so this can never be detected automatically. |

Anything else goes to `needs_review` and does not download. A missing `license` field means unknown, never permitted.

A rights basis covers copyright only. YouTube's Terms separately restrict downloading and automated access unless the service or YouTube permits it ([YouTube Terms of Service](https://yt-terms.static.usercontent.goog/pdf/terms/20231215/en_us_20231215.pdf)). Show that fact once, on first run, with an acknowledgement checkbox. Do not claim anywhere in the UI or docs that the app makes a download legal or compliant.

### Non-goals: do not build these
- DRM removal, or any bypass of bot checks, age gates, paywalls, members-only or region restrictions. No PO-token tooling, proxy rotation or client spoofing.
- Browser cookie import or YouTube sign-in. For private uploads, show a message pointing to YouTube Studio's own download feature.
- Sites other than YouTube. Livestream capture. Uploading or re-publishing.
- Transcription, AI summaries, or caption download. Sim can do this downstream.
- Cloud sync, multi-user support, telemetry, a web server, or a plugin system.
- A video editor, or a media library beyond search, filter, play and open folder.

## 2. Decisions already made

| Topic | Decision |
|---|---|
| Python | 3.12 or newer. yt-dlp itself needs 3.11+ ([yt-dlp README](https://github.com/yt-dlp/yt-dlp#dependencies)). |
| GUI | PySide6 with Qt Widgets and a QSS theme. QtMultimedia for playback. No QML, no web view. |
| CLI | Typer |
| Validation | Pydantic v2 at every boundary: settings, yt-dlp JSON, IPC, Sim |
| Database | Standard-library `sqlite3`, WAL mode, hand-written SQL migrations. No ORM. |
| HTTP | `httpx`, for thumbnails, release checks and Sim only |
| Secrets | `SIM_API_KEY` environment variable first, then the OS keychain through `keyring` |
| Paths | `platformdirs` for config, data, cache and logs |
| Processes | `subprocess.Popen` plus `psutil` for process trees |
| Quality tools | pytest, pytest-qt, ruff, mypy `--strict` on everything except `gui/` |
| Platforms | Windows 10/11 first. macOS and Linux MUST pass the same non-GUI tests. |
| yt-dlp | An external executable. Never `import yt_dlp`. |
| Library location | `~/Videos/TubeVault`, user-configurable |
| Defaults | Best quality up to 1080p, MKV, normalization on, 1 concurrent download, Sim hook off |
| App name | TubeVault, package `tubevault`. Keep the name in one constant. |

Pin direct dependencies in `pyproject.toml` and commit a lock file. Look up current versions; do not write version numbers from memory.

## 3. Architecture and module boundaries

```text
CLI (Typer) ----\
                 >--> engine.Service --> engine pipeline --> infra adapters --> yt-dlp, ffmpeg, SQLite, disk, Sim
GUI (PySide6) --/           |
      ^                     v
      \------ EventBus (typed, Qt-free)
```

| Package | Owns | MUST NOT |
|---|---|---|
| `domain/` | Models, state machine, rights policy, URL parsing, format presets, error codes, error classifier. Pure functions. | Do I/O, or import from any other package |
| `infra/` | `ProcessRunner`, `YtDlpClient`, `FfmpegClient`, `BinaryResolver`, `Database` and repositories, `FileStore`, `SecretStore`, `SimClient`, `ThumbnailCache` | Contain queue policy, or import `engine`, `cli`, `gui` |
| `engine/` | `Service` facade, scheduler, pipeline, recovery, disk guard, outbox worker, event bus | Import `cli`, `gui`, PySide6 or Typer |
| `export/` | Study Vault Markdown, `archive.jsonl` | Start processes or change job state |
| `cli/` | Argument parsing, text and JSON output | Touch `infra` directly |
| `gui/` | Widgets, view models, the Qt bridge | Touch `infra` directly, run SQL, or block the UI thread |

Enforce these rules with a test that parses imports using `ast`.

### Service facade: the only API the CLI and GUI may use

```python
class Service(Protocol):
    def add_url(self, url: str, opts: JobOptions) -> AddResult: ...
    def expand_playlist(self, url: str) -> PlaylistPreview: ...
    def add_batch(self, urls: Sequence[str], opts: JobOptions) -> BatchResult: ...
    def set_rights(self, job_id: str, basis: RightsBasis, evidence: str | None) -> Job: ...
    def pause(self, job_id: str) -> None: ...
    def resume(self, job_id: str) -> None: ...
    def cancel(self, job_id: str) -> None: ...
    def retry(self, job_id: str) -> Job: ...
    def list_jobs(self, flt: JobFilter) -> list[Job]: ...
    def search_archive(self, query: ArchiveQuery) -> list[ArchiveItem]: ...
    def read_log(self, job_id: str, tail: int = 500) -> list[str]: ...
    def health(self) -> SystemHealth: ...
    def update_ytdlp(self) -> UpdateResult: ...
    def rebuild_exports(self) -> ExportReport: ...
    def subscribe(self, fn: Callable[[Event], None]) -> Unsubscribe: ...
```

### Threads and processes
- One scheduler thread, plus one worker thread per running job. Each child process has two reader threads, one for stdout and one for stderr. Reading them in sequence can deadlock.
- One SQLite connection per thread, with `foreign_keys=ON`, `journal_mode=WAL` and `busy_timeout=5000`.
- Only one process may run the queue. It holds an exclusive OS file lock on `engine.lock`. A second GUI launch focuses the first window. A CLI command without the lock still reads and enqueues, and requests pause or cancel by writing `jobs.control_request`, which the lock holder polls every 500 ms.
- The GUI receives engine events through one `QObject` bridge that emits Qt signals over queued connections. Limit progress repaints to 4 per second per card.

## 4. External process contracts

General rules:
- Always pass an argument list with `shell=False`. Put `--` before the URL. Decode as UTF-8 with `errors="replace"`. Use `stdin=DEVNULL`.
- Remove `SIM_API_KEY` from the child environment.
- On POSIX use `start_new_session=True`. On Windows use `CREATE_NO_WINDOW`.
- Save the redacted argument list and all raw output to `logs/jobs/<job_id>.log`, rotated at 5 MB.

### 4.1 URL validation
Accept `https` URLs on `youtube.com`, `www.youtube.com`, `m.youtube.com` and `youtu.be` only. Match the exact hostname, never a substring. Accept watch, shorts and playlist forms. Video IDs match `[A-Za-z0-9_-]{11}`. Rebuild a canonical URL from the parsed ID and pass only that to yt-dlp. A watch URL that also has `list=` adds the single video, and the UI offers "Add whole playlist".

### 4.2 Binary resolution
For each of `yt-dlp`, `ffmpeg`, `ffprobe` and `deno`, use the first that works: the path in settings, the app-managed directory, then `PATH`. Run its version command with a 10-second timeout.

- YouTube extraction needs a JavaScript runtime. Deno 2.3.0 or newer is recommended and enabled by default, and official yt-dlp executables already bundle the solver scripts ([yt-dlp EJS guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS)). Treat a missing runtime as a health problem, not as an optional extra.
- "Install or update yt-dlp" downloads the official release executable for the platform into the app-managed directory, checks it against the release's `SHA2-256SUMS`, runs `--version`, then swaps it in atomically and keeps the previous one for rollback. It runs only when the user clicks, and never while a job is running.
- Never install ffmpeg or Deno automatically. Show per-platform instructions and a "Choose file" button.

### 4.3 Metadata probe
```text
yt-dlp --ignore-config --no-plugin-dirs --no-playlist --no-color --encoding utf-8
       --dump-single-json --js-runtimes deno:<path> -- <url>
```
For playlists, replace `--no-playlist` with `--yes-playlist --flat-playlist`. Flat entries can lack license data, so probe each selected video individually before its rights check. Reject videos whose `live_status` is `is_live`, `is_upcoming` or `post_live`.

### 4.4 Download
```text
yt-dlp --ignore-config --no-plugin-dirs --no-playlist --no-color --encoding utf-8
       --newline --progress --no-simulate --progress-delta 0.5 --continue --part
       --sleep-requests 1
       --js-runtimes deno:<path> --ffmpeg-location <dir>
       -P home:<ABSOLUTE staging/job_id> -P temp:tmp
       -o %(id)s.%(ext)s
       <format arguments from 4.5>
       --progress-template "download:@@PROG@@%(progress.{status,downloaded_bytes,total_bytes,total_bytes_estimate,speed,eta,fragment_index,fragment_count})j|%(info.format_id)j"
       --progress-template "postprocess:@@POST@@%(progress.{status,postprocessor})j"
       --print "before_dl:@@META@@%(.{id,title,license,ext,filesize_approx})j"
       --print "before_dl:@@FMTS@@%(requested_formats.:.{format_id,filesize,filesize_approx,height})j"
       --print "after_move:@@FILE@@%(filepath)j"
       -- <url>
```

These behaviors were observed with yt-dlp 2026.12.12 on Linux, against a local test server rather than YouTube. Cover each with a fixture:
- `@@PROG@@`, `@@META@@`, `@@FMTS@@` and `@@FILE@@` arrive on **stdout**. `@@POST@@` arrives on **stderr**. Parse both streams with the same parser.
- Null fields are **omitted** from the JSON. Every field is optional.
- `home:` must be absolute and `temp:` relative to it. A relative path in both produces nested folders.
- Video and audio download one after another, so percent restarts at zero. Compute progress as the sum of downloaded bytes over the sum of expected bytes, keyed by `format_id`. If any total is unknown, show an indeterminate bar. Never let the bar move backward within a stage.
- If `rate_limit_kbps` is set, add `--limit-rate <N>K` before the format arguments.
- Do not use `--download-archive`. A job is archived only after normalization and verification, which yt-dlp cannot know about.
- Lines without a known prefix go to the log. A malformed prefixed line is logged and skipped; it never crashes a job.

### 4.5 Format presets

| Key | Label | Arguments |
|---|---|---|
| `best` | Best available | `-f "bv*+ba/b"` |
| `v2160`, `v1440`, `v1080`, `v720`, `v480` | Up to N p | `-f "bv*[height<=N]+ba/b[height<=N]"` |
| `a_m4a` | Audio, M4A | `-f "ba[ext=m4a]/ba/b" -x --audio-format m4a` |
| `a_opus` | Audio, Opus | `-f "ba[acodec^=opus]/ba/b" -x --audio-format opus` |
| `a_mp3` | Audio, MP3 | `-f "ba/b" -x --audio-format mp3 --audio-quality 0` |

Video containers:
- `mkv` (default): `--merge-output-format mkv --remux-video mkv`
- `mp4`: `--merge-output-format mp4 --remux-video mp4 -S "vcodec:h264,lang,quality,res,fps,hdr:12,acodec:aac"`. The UI MUST say this favors compatibility and may choose a lower resolution.

Never raise or lower the user's quality choice silently. See `FORMAT_UNAVAILABLE` in §8.

### 4.6 Loudness normalization
Two ffmpeg passes using `loudnorm`. The default target is EBU R128: `I=-23`, `TP=-1`, `LRA=11`. Also offer a "Louder, for headphones and laptops" preset: `I=-16`, `TP=-1.5`, `LRA=11`.

Pass 1, measure. The JSON is the last `{...}` block on **stderr**:
```text
ffmpeg -hide_banner -nostdin -nostats -i <in> -map 0:a:0
       -af loudnorm=I=<I>:TP=<TP>:LRA=<LRA>:print_format=json -f null -
```
Pass 2, apply. Video and subtitles are copied; only audio is re-encoded:
```text
ffmpeg -hide_banner -nostdin -nostats -y -progress pipe:1 -i <in>
       -map 0:v? -map 0:a:0 -map 0:s? -c copy -c:a:0 <encoder> -b:a:0 192k -ar 48000
       -filter:a:0 loudnorm=I=<I>:TP=<TP>:LRA=<LRA>:measured_I=<input_i>:measured_TP=<input_tp>:measured_LRA=<input_lra>:measured_thresh=<input_thresh>:offset=<target_offset>:linear=true:print_format=json
       <name>.norm.partial.<ext>
```
- Encoder: `aac` for mkv, mp4 and m4a; `libopus` for opus; `libmp3lame` for mp3.
- Always set `-ar`. The filter can upsample to 192 kHz internally, and it falls back to dynamic mode when a linear gain cannot meet the target ([FFmpeg filter documentation](https://ffmpeg.org/ffmpeg-filters.html#loudnorm)). Store the `normalization_type` that pass 2 reports. Do not assume `linear`.
- Silent audio measures as `-inf`. If any measured value is not finite, or there is no audio stream, skip pass 2, record `loudness.status = "skipped"` with a reason, and continue.
- For progress, divide `out_time_us` by the duration. Do not use `out_time_ms`: despite its name it holds microseconds.

### 4.7 Stopping a process
yt-dlp flushes its partial file on SIGINT. In testing, SIGTERM and SIGKILL lost the buffered data, and the next run started from zero.

- POSIX: send SIGINT to the process group, wait 8 seconds, then SIGTERM, wait 3 seconds, then SIGKILL.
- Windows: a windowless app cannot reliably send Ctrl+C to a child. Terminate the whole tree with `psutil`, children first. Accept that the most recent buffered data may be lost.
- Decide between paused, cancelled and failed from the recorded user intent, never from the exit code. An interrupted yt-dlp exits with 1, the same as an ordinary error.

## 5. State and data

### 5.1 Job states

| State | Meaning | Allowed next states |
|---|---|---|
| `probing` | Reading metadata | `needs_review`, `queued`, `failed`, `cancelled` |
| `needs_review` | No rights basis yet | `queued`, `cancelled` |
| `queued` | Waiting for a slot | `running`, `paused`, `cancelled` |
| `running` | A stage is executing | `completed`, `paused`, `retry_wait`, `failed`, `cancelled`, `queued` (crash recovery only) |
| `paused` | Stopped by the user or by a guard | `queued`, `cancelled` |
| `retry_wait` | Waiting until `next_attempt_at` | `queued`, `paused`, `cancelled` |
| `failed` | Stopped with an `error_code` | `queued` (retry), `cancelled` |
| `completed`, `cancelled` | Final | none |

Stages while `running`: `download`, `merge`, `measure`, `normalize`, `verify`, `finalize`. Implement transitions in one pure function that raises `InvalidTransition`. Write the state change and its `job_events` row in the same transaction.

Pause means stop the process and keep partial files. Resume starts yt-dlp again with `--continue`. ffmpeg cannot resume, so pausing during `measure` or `normalize` deletes `*.norm.partial.*` and restarts at `measure`.

### 5.2 SQLite schema, version 1

```sql
CREATE TABLE batches (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('playlist','batch')),
  title TEXT,
  source_url TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  batch_id TEXT REFERENCES batches(id) ON DELETE SET NULL,
  video_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  title TEXT,
  channel TEXT,
  channel_id TEXT,
  duration_s REAL,
  upload_date TEXT,
  thumbnail_path TEXT,
  metadata_json TEXT,
  license_raw TEXT,
  rights_basis TEXT CHECK (rights_basis IN ('own_upload','creative_commons','public_domain')),
  rights_evidence TEXT,
  rights_confirmed_at TEXT,
  format_key TEXT NOT NULL,
  container TEXT NOT NULL CHECK (container IN ('mkv','mp4','m4a','opus','mp3')),
  loudness_preset TEXT NOT NULL CHECK (loudness_preset IN ('off','r128','loud')),
  state TEXT NOT NULL CHECK (state IN ('probing','needs_review','queued','running','paused',
                                       'retry_wait','completed','failed','cancelled')),
  stage TEXT CHECK (stage IN ('download','merge','measure','normalize','verify','finalize')),
  progress_json TEXT,
  queue_pos INTEGER NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  error_code TEXT,
  error_detail TEXT,
  control_request TEXT CHECK (control_request IN ('pause','cancel')),
  worker_pid INTEGER,
  worker_started_at REAL,
  final_path TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  CHECK (state NOT IN ('queued','running','completed') OR rights_basis IS NOT NULL),
  CHECK (rights_basis IS NOT 'public_domain' OR length(trim(coalesce(rights_evidence,''))) > 0)
);
CREATE UNIQUE INDEX ux_jobs_active ON jobs(video_id, format_key, container, loudness_preset)
  WHERE state NOT IN ('completed','failed','cancelled');
CREATE INDEX ix_jobs_queue ON jobs(state, queue_pos);

CREATE TABLE archive_items (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL UNIQUE REFERENCES jobs(id),
  video_id TEXT NOT NULL,
  canonical_url TEXT NOT NULL,
  title TEXT NOT NULL,
  channel TEXT,
  channel_id TEXT,
  upload_date TEXT,
  duration_s REAL,
  format_key TEXT NOT NULL,
  container TEXT NOT NULL,
  loudness_preset TEXT NOT NULL,
  loudness_json TEXT,
  height INTEGER,
  vcodec TEXT,
  acodec TEXT,
  rel_path TEXT NOT NULL UNIQUE,
  size_bytes INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  license_raw TEXT,
  rights_basis TEXT NOT NULL,
  rights_evidence TEXT,
  attribution TEXT,
  vault_rel_path TEXT,
  vault_status TEXT NOT NULL DEFAULT 'pending' CHECK (vault_status IN ('pending','written','error')),
  missing_since TEXT,
  completed_at TEXT NOT NULL,
  UNIQUE (video_id, format_key, container, loudness_preset)
);

CREATE TABLE job_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  ts TEXT NOT NULL,
  level TEXT NOT NULL CHECK (level IN ('info','warning','error')),
  code TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE INDEX ix_events_job ON job_events(job_id, id);

CREATE TABLE sim_outbox (
  id TEXT PRIMARY KEY,
  archive_item_id TEXT NOT NULL UNIQUE REFERENCES archive_items(id) ON DELETE CASCADE,
  run_id TEXT NOT NULL UNIQUE,
  payload_json TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('pending','sending','accepted','completed','failed','uncertain')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  http_status INTEGER,
  last_error TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

PRAGMA user_version = 1;
```

Rules: IDs are UUID4 strings. Timestamps are UTC ISO 8601. Persist `progress_json` at most once per second. Back up the database file before every migration. Refuse to open a database with a newer `user_version`.

### 5.3 JSON archive log
SQLite is the source of truth. `archive.jsonl` in the library root is a portable copy, one object per line, appended after commit and fully rebuildable through a temporary file and `os.replace`.

```json
{"schema_version": 1, "id": "0b8e6c1e-3d0f-4a55-9a43-6f0d0f7c2b11", "video_id": "AAAAAAAAAAA", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA", "title": "Example lecture", "channel": "Example Channel", "channel_id": "UCxxxxxxxxxxxxxxxxxxxxxx", "upload_date": "2026-01-15", "duration_s": 1830.0, "file": "Example Channel/2026-01-15 - Example lecture [AAAAAAAAAAA].mkv", "size_bytes": 412345678, "sha256": "<64 hex characters>", "format_key": "v1080", "container": "mkv", "loudness": {"status": "applied", "preset": "r128", "target_i": -23.0, "input_i": -17.4, "mode": "linear"}, "license_raw": "Creative Commons Attribution license (reuse allowed)", "rights_basis": "creative_commons", "rights_evidence": null, "completed_at": "2026-12-22T11:40:00Z"}
```

### 5.4 Files on disk
```text
<library>/<channel>/<YYYY-MM-DD> - <title> [<video_id>].<ext>
<library>/Study Vault/<YYYY-MM-DD> - <title> [<video_id>].md
<library>/archive.jsonl
<library>/.staging/<job_id>/            same volume as the library, so the final move is atomic
```
If two formats of the same video are archived, add ` (<format_key>)` before the extension. Sanitize for Windows on every platform: reserved names, trailing dots and spaces, control characters. Trim the title so the full path stays under 240 characters. Never overwrite an existing library file. Confirm every resolved path is inside the library root.

### 5.5 Study Vault note
```markdown
---
video_id: "AAAAAAAAAAA"
title: "Example lecture"
channel: "Example Channel"
url: "https://www.youtube.com/watch?v=AAAAAAAAAAA"
upload_date: 2026-01-15
duration: "00:30:30"
rights_basis: creative_commons
license: "Creative Commons Attribution license (reuse allowed)"
media: "../Example Channel/2026-01-15 - Example lecture [AAAAAAAAAAA].mkv"
tags: [tubevault]
---
<!-- tubevault:begin -->
# Example lecture

**Attribution:** "Example lecture" by Example Channel, [source](https://www.youtube.com/watch?v=AAAAAAAAAAA), licensed under CC BY.

## Chapters
- [00:00](https://www.youtube.com/watch?v=AAAAAAAAAAA&t=0s) Introduction

## Description
(original description, escaped)
<!-- tubevault:end -->

## My notes

## Questions to review
```
Re-export replaces only the frontmatter keys the app owns and the text between the two markers. Everything else the user wrote MUST stay byte-for-byte identical. If the markers are missing or duplicated, leave the note alone, write a `.new.md` file beside it and set `vault_status = 'error'`. CC BY requires credit, so the attribution line is mandatory for `creative_commons` items. Emit YAML with a real serializer, never by joining strings.

### 5.6 Settings
`settings.json`, validated by Pydantic and written atomically: `library_dir`, `own_channel_ids`, `default_format`, `default_container`, `loudness_preset`, `max_concurrent` (1 to 3), `job_gap_seconds` (default 10), `disk_reserve_gb` (default 5), `rate_limit_kbps`, `binary_paths`, `check_updates`, `tos_acknowledged_at`, `sim.enabled`, `sim.workflow_id`, `sim.input_map`. It MUST NOT hold any secret. If the file is corrupt, rename it to `.bad`, load defaults and tell the user.

## 6. GUI: exact mapping from mockup to code

Main window: `QMainWindow` with a left `Sidebar`, a top `AddBar`, a central `QStackedWidget` and a `QStatusBar`. Minimum size 1100 x 700. View models are plain `QObject`s fed by the engine bridge. Widgets contain no business logic. Give every widget below the listed `objectName`, because the tests use them.

### 6.1 Sidebar

| Mockup element | Widget and `objectName` | State source | Action |
|---|---|---|---|
| Active Queue | `NavButton#navQueue` with count badge | `QueueVM.open_count`: all jobs except completed and cancelled | Show `QueuePage` |
| Completed Archive | `NavButton#navArchive` | `ArchiveVM.total` | Show `ArchivePage` |
| Study Vault | `NavButton#navVault`, warning dot | `VaultVM.error_count > 0` | Show `VaultPage` |
| Media Player | `NavButton#navPlayer` | `PlayerVM.current_item` | Show `PlayerPage` |
| Settings & Engines | `NavButton#navSettings`, warning dot | `HealthVM.has_problem` | Show `SettingsPage` |

### 6.2 Top bar

| Mockup element | Widget and `objectName` | State source | Action |
|---|---|---|---|
| URL field | `QLineEdit#urlInput` | `AddBarVM.url_state`: empty, valid video, valid playlist, invalid | Validate locally on every edit. Show the reason below the field. Enter means Add. |
| Format/quality picker | `QComboBox#formatPicker` | Presets in §4.5, default from settings | Set `JobOptions.format_key` |
| Container picker | `QComboBox#containerPicker` | Hidden for audio presets | Set `JobOptions.container` |
| Normalize switch | `QCheckBox#normalizeToggle` | `settings.loudness_preset` | Set `JobOptions.loudness_preset` |
| Add to Queue | `QPushButton#addButton` | Enabled if the URL is valid, the terms notice is acknowledged and yt-dlp is healthy. Otherwise the tooltip gives the reason. | `Service.add_url` on a worker thread, then clear the field on success only |
| Batch/Playlist | `QPushButton#batchButton` | Enabled when yt-dlp is healthy | Open `BatchDialog` |

`BatchDialog` has two tabs. **Paste links:** one URL per line, with a valid, duplicate or invalid result for each. **Playlist:** loads a preview, shows checkboxes with title and duration, and labels rights as "Checked when added". It adds only what the user ticks and warns above 50 items.

### 6.3 Queue card (`JobCard#job_<id>`)
Use a `QListView` with a delegate, or a recycled widget list. 500 jobs must scroll smoothly.

| Mockup element | Widget | Bound field | Rule |
|---|---|---|---|
| Thumbnail | `QLabel#thumb` | `thumbnail_path` | Load from cache off the UI thread; placeholder until ready. Fetch over HTTPS from `i.ytimg.com` only, 2 MB limit. |
| Duration | `QLabel#duration` | `duration_s` | `H:MM:SS`, or `--:--` if unknown |
| Title, channel | `ElidedLabel#title`, `#channel` | `title`, `channel` | Plain text format only, so a title can never render as HTML |
| License tag | `Tag#license` | `rights_basis`, `license_raw` | "My upload", "CC BY", "Public domain (declared)" or "Needs review". Text as well as color. |
| Progress bar | `QProgressBar#progress` | `progress.percent` | Indeterminate if null |
| Stage line | `QLabel#stage` | `state`, `stage` | For example "Downloading", "Merging", "Measuring loudness", "Retrying in 0:42" |
| Speed / ETA | `QLabel#speed`, `#eta` | `progress.speed_bps`, `progress.eta_s` | Only during `download`; otherwise hidden |
| Pause / Resume | `QToolButton#pauseButton` | `state` | See the matrix below |
| Cancel | `QToolButton#cancelButton` | `state` | Confirm only if more than 100 MB is already downloaded |
| Log | `QToolButton#logButton` | always | Open `LogDrawer`: live tail, copy, open file |

| State | Pause button | Cancel | Extra action |
|---|---|---|---|
| `probing` | disabled | enabled | none |
| `needs_review` | hidden | enabled | "Review rights" |
| `queued` | Pause | enabled | reorder by drag |
| `running` | Pause; disabled in `verify` and `finalize` | enabled; disabled in `finalize` | none |
| `paused` | Resume | enabled | none |
| `retry_wait` | Pause | enabled | "Retry now" |
| `failed` | hidden | "Dismiss" | "Retry", plus the fix from §8 |
| `completed` | hidden | hidden | card leaves the queue after 3 seconds; toast with "Open" |

After a click, disable the button and show "Pausing..." or "Cancelling..." until the engine confirms. Never show a state the engine has not reported.

`RightsDialog` shows the title, channel and raw license text. It offers "This is my channel" and "Public domain" with a required reason. It has no "download anyway" option.

### 6.4 Other pages
- **Completed Archive:** `QTableView#archiveTable` over a paged model, with search, filters for rights and format, and actions Play, Open folder, Open note and Copy attribution. A missing file shows a "File missing" tag and a Relocate action. Removing an entry asks separately whether to delete the file too, defaulting to no.
- **Study Vault:** note list, read-only Markdown preview with remote images disabled, Open in editor, Re-export and Re-export all.
- **Media Player:** `QMediaPlayer` with `QVideoWidget`, play/pause, seek, volume, speed 0.5 to 2.0, and Space, Left and Right shortcuts. If Qt reports an unsupported codec, show "Open in system player". Do not transcode.
- **Settings & Engines:** one `EngineRow` each for yt-dlp, ffmpeg, ffprobe and Deno, showing path, version, status and the action Update, Choose file or How to install. Also library folder, defaults, my channels, disk reserve and Sim. The Sim key field is write-only: it shows "Saved in keychain", "From environment" or "Not set", never the value.

### 6.5 Status bar

| Mockup element | `objectName` | Source | Refresh |
|---|---|---|---|
| yt-dlp version | `#statusYtdlp` | `health.ytdlp`: version, ok, outdated or missing | At start, after an update, after a failed job |
| ffmpeg status | `#statusFfmpeg` | `health.ffmpeg` and `health.ffprobe` | Same |
| Free disk space | `#statusDisk` | `shutil.disk_usage(library_dir)`; amber below 2x reserve, red below reserve | Every 5 s |
| Active queue count | `#statusQueue` | "N running, M waiting" from `QueueVM` | On event |

Clicking an engine item opens Settings & Engines.

### 6.6 Theme and accessibility
Define the tokens once in `gui/theme.py` and generate the QSS from them.

| Token | Value | | Token | Value |
|---|---|---|---|---|
| `bg` | `#0F1318` | | `accent` | `#4C9AFF` |
| `surface` | `#161B22` | | `success` | `#3FB97F` |
| `surface_raised` | `#1E252E` | | `warning` | `#E0A63A` |
| `text` | `#E6EAF0` | | `danger` | `#F0716A` |
| `text_muted` | `#9AA6B5` | | text on `accent` | `#0F1318` |

All of these text colors reach at least 4.5:1 contrast on all three backgrounds. Keep that if you change any. Every control is reachable by keyboard with a visible focus ring and has an accessible name. Color never carries meaning alone. Every page has an empty, loading and error state. The layout must hold at 200% display scaling. All user-facing strings go through `tr()`.

## 7. Command line

```text
tubevault add URL... [--format v1080] [--container mkv] [--loudness r128|loud|off]
                     [--public-domain "reason"]
tubevault batch FILE            one URL per line, # starts a comment
tubevault playlist URL [--select 1-5,8 | --all]
tubevault list [--state ...]    tubevault log ID [--follow]
tubevault pause|resume|cancel|retry ID
tubevault run [--until-idle]    run the queue in this terminal
tubevault archive search TEXT   tubevault export [--vault] [--jsonl]
tubevault channels add ID       tubevault doctor
tubevault sim set-key|test      set-key reads from a hidden prompt, never an argument
tubevault gui
```
Every read command and `doctor` support `--json`, with data on stdout and messages on stderr. Exit codes: 0 success, 1 unexpected error, 2 bad usage, 3 missing or broken dependency, 4 rights review needed, 5 one or more jobs failed, 6 not enough disk space, 130 interrupted.

## 8. Failure modes and recovery

Classify from evidence in this order: recorded user intent, disk state, matched error text, exit code. Keep the text patterns in one data table with a fixture for each. The patterns below exist in yt-dlp 2026.12.12 unless marked †; confirm the † patterns against the installed version, and send anything unmatched to `UNKNOWN`.

| Code | Detected by | Automatic action | What the user sees |
|---|---|---|---|
| `YTDLP_MISSING`, `YTDLP_BROKEN` | Resolver finds none, or the version command fails | Hold the queue. Jobs stay `queued`. | "yt-dlp isn't installed" with Install |
| `YTDLP_OUTDATED` | Version date over 60 days old, or an update check finds a newer one | Warn only. Never block, never auto-update. | Amber status and Update |
| `FFMPEG_MISSING` | ffmpeg or ffprobe not resolved | Hold the queue **before** download. yt-dlp only warns when it cannot merge, which leaves separate files behind. | How to install, Choose file |
| `JS_RUNTIME_MISSING` | Resolver, or `No supported JavaScript runtime` | Hold the queue | How to install Deno |
| `CHALLENGE_FAILED` | `n challenge solving failed` with no usable format | No retry | "Update yt-dlp and Deno, then retry" |
| `FORMAT_UNAVAILABLE` | `Requested format is not available` | No retry and no silent substitute | List the available heights and let the user choose one |
| `RATE_LIMITED` | `HTTP Error 429` | Pause the **whole queue** for 15, 30, then 60 minutes. After the third, set jobs to `paused`. | Countdown, with advice to wait |
| `BOT_CHECK` | `not a bot` | Pause the queue. No retry and no workaround. | "YouTube is asking for verification. Try again later." |
| `ACCESS_RESTRICTED` | `Private video`, `confirm your age`, `members-only` † | Fail, no retry | Plain reason. For own private uploads, point to YouTube Studio. |
| `VIDEO_UNAVAILABLE` | `Video unavailable` †, `HTTP Error 404` | Fail, no retry | Reason |
| `DRM_PROTECTED` | `DRM protected` | Fail, no retry | "Not supported" |
| `LIVE_NOT_SUPPORTED` | `live_status` from the probe | Fail, no retry | "Try again after the stream has been processed" |
| `NETWORK` | Timeouts, DNS, connection reset, HTTP 5xx | Retry after 10 s, 60 s and 5 min, keeping partials. If offline, use one shared wait, not one per job. | "Retrying in ..." |
| `STALLED` | No output and no staging file growth for 180 s during `download` | Stop the process, then treat as `NETWORK` | Same |
| `DISK_LOW` | Preflight or running check below | Preflight: hold the job. Running: stop all jobs as `paused`, keep partials. | Needed and free space, Change folder |
| `DISK_FULL` | `Errno 28`, `No space left on device`, Windows error 112 | Same as `DISK_LOW` | Same |
| `FFMPEG_FAILED` | Non-zero exit, or no output file | Delete the partial, retry the stage once, then fail but keep the downloaded file | "Retry" or "Save without normalizing" |
| `VERIFY_FAILED` | See the verification rules | Clear staging, retry once from download, then fail | Which check failed |
| `PERMISSION` | `PermissionError` on staging or library | Retry the move 5 times over 10 s, since antivirus may hold the file, then fail | Path, Choose another folder |
| `RIGHTS_REQUIRED` | Rights policy | Move to `needs_review` | Review rights |
| `DUPLICATE` | Unique index or archive lookup | Do not create a job | "Already archived" with Open, or a link to the existing card |
| `DB_ERROR` | SQLite error | Stop the queue safely. Never delete or recreate the database. | Backup location and log |
| `UNKNOWN` | Anything else | One retry, then fail | Last error line and Open log |

### 8.1 Disk rules
Estimated size is the sum of the requested formats. If unknown, use duration times 0.6 MB/s up to 720p, 1 MB/s for 1080p, 2 MB/s for 1440p, 4 MB/s for 2160p and `best`, and 0.05 MB/s for audio.

- Before start, require `2.1 x estimate + reserve` free. Merging and normalizing each need the input and output at the same time.
- Subtract the remaining needs of jobs that are already running.
- Check every 5 seconds while running. Pause everything when free space drops below half the reserve.

### 8.2 Cancellation
1. Save the intent first, then stop the process as described in §4.7.
2. Wait for the process and its children to exit before deleting anything. Windows locks open files.
3. Delete only `<library>/.staging/<job_id>/`, after checking the resolved path is inside `.staging` and is not a symlink.
4. Set `cancelled` only once cleanup succeeds. If it fails, still set `cancelled`, log a warning and leave the folder for the startup sweep.
5. Cancel is idempotent. Once `finalize` begins, cancel is refused, so a job is either fully archived or not archived at all.

### 8.3 Verification and commit order
1. **Verify** with ffprobe: the file is non-empty and readable, has audio, has video if a video preset was chosen, and its duration is within the larger of 2 seconds or 1% of the expected value. A source with no audio passes with a warning.
2. Compute SHA-256.
3. Save `final_path`, then move the file with `os.replace`.
4. In **one transaction**, insert the `archive_items` row, set the job to `completed`, and insert the `sim_outbox` row if Sim is on.
5. Append to `archive.jsonl`, write the study note, delete staging. A failure here marks the export for repair. It never fails the job or removes the media file.

### 8.4 Crash recovery at startup, after taking the lock
1. For each `running` job, if `worker_pid` is alive **and** its creation time matches `worker_started_at`, stop that process tree. Never kill by PID alone.
2. If `final_path` is set and the file exists and passes verification, complete the commit from step 4 above. Otherwise set the job to `queued`, keeping partials.
3. Delete `*.norm.partial.*`. Delete staging folders with no matching open job if they are over 24 hours old.
4. Return outbox rows in `sending` to `pending` with the **same** `run_id`.
5. Repair any pending vault or JSONL exports.

## 9. Optional Sim hook

Off by default. Failures here never affect a download.

```http
POST https://www.sim.ai/api/v2/workflows/554e6342-25e3-46de-941f-2518da971e32/execute
X-API-Key: <from env or keychain>
X-Run-Id: <sim_outbox.run_id>
Content-Type: application/json
```
```json
{
  "input": {
    "event": "archive.completed",
    "video_id": "AAAAAAAAAAA",
    "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA",
    "title": "Example lecture",
    "channel": "Example Channel",
    "duration_s": 1830,
    "rights_basis": "creative_commons",
    "license": "Creative Commons Attribution license (reuse allowed)",
    "description": "First 4000 characters",
    "completed_at": "2026-12-22T11:40:00Z"
  },
  "async": true
}
```

- The keys inside `input` must match the workflow's trigger field names, and ordinary calls run the active deployment rather than the draft ([Sim API deployment guide](https://docs.sim.ai/workflows/deployment/api)). `sim.input_map` lets the user rename or drop fields without a code change.
- Never send file paths, file contents, logs or `rights_evidence`. The settings page lists exactly which fields are sent.
- The workflow ID is a setting that defaults to the ID above. The host is fixed to `https://www.sim.ai`. Do not follow redirects.
- Create `run_id` as `tubevault-<archive_item_id>` before the first send and never change it.

Response handling, based on Sim's [execute endpoint reference](https://docs.sim.ai/api-reference/workflows/executeWorkflowV2):

| Response | Action |
|---|---|
| `202` | `accepted`. Poll `GET /api/v2/workflows/{id}/runs/{runId}` after 10 s, then with backoff up to 5 minutes, for at most 1 hour. |
| Poll returns `completed`, `failed` or `cancelled` | Store as `completed`, or as `failed` with the error. A failed run is not re-sent automatically. |
| Poll returns `paused` | Keep `accepted` and show "Waiting in Sim" |
| `409` with `RUN_ID_CONFLICT` | The ID was already claimed. Never create a new ID. Poll; if the run cannot be found, set `uncertain`. |
| `503` with `ASYNC_ENQUEUE_AMBIGUOUS` | The run may have started. Poll with the same ID; if unresolved, set `uncertain`. |
| `429`, or another `5xx` | Retry with the same ID, honoring `Retry-After`; at most 5 attempts |
| Timeout or lost connection | Retry once with the same ID. A `409` then means the first send arrived. |
| `400`, `401`, `402`, `403`, `404`, `413`, `415` | `failed`, no retry. Show a specific message, for example "Sim rejected the API key". |

"Send again" on an `uncertain` row requires confirmation that it may run twice. "Test connection" calls a read-only endpoint; it MUST NOT execute the workflow.

## 10. Security and privacy
- Treat every title, description, playlist and file name as untrusted: plain text in Qt, escaped in Markdown, sanitized in paths.
- One redaction filter on all loggers removes the Sim key value, `X-API-Key` headers and the user's home path. Exceptions that include request headers must pass through it.
- If no secure keychain backend is available, say so and support only the environment variable. Never fall back to a plain file.
- No telemetry. No update check unless `check_updates` is on or the user clicks.

## 11. Phased plan and acceptance tests

Finish each phase before starting the next. At the end of each, run `ruff check`, `mypy` and `pytest`, paste the real summary output, list anything incomplete, and commit. Never report a test you did not run. Never weaken, skip or delete a test to get a pass.

| Phase | Build | Accepted when |
|---|---|---|
| **1. Domain and storage** | Models, state machine, rights policy, URL parser, presets, classifier, migrations, repositories, settings | Every allowed and forbidden transition is tested. The database itself rejects a `queued` job without a rights basis. `https://youtube.com.evil.example/watch?v=...` is rejected. The import-boundary test passes. |
| **2. Process adapters** | `ProcessRunner`, resolver, yt-dlp and ffmpeg clients, parsers, fakes | T01 to T12 pass with no network and no real binaries |
| **3. Engine** | Service, scheduler, pipeline, disk guard, recovery, exports | T13 to T24 pass. Killing the engine at each of the six stages and restarting gives exactly one archive row and one library file. |
| **4. CLI** | All commands in §7 | A full add, run, search and export flow passes against fake binaries. JSON output validates. Every exit code is tested. |
| **5. GUI** | All of §6 | T25 to T30 pass with `QT_QPA_PLATFORM=offscreen`. Screenshots of every page and every card state are saved, inspected and fixed. With 500 jobs and 3 active, no UI-thread task exceeds 50 ms. |
| **6. Sim hook** | Outbox, client, settings UI | T31 to T35 pass using `httpx.MockTransport`. No test contacts Sim. |
| **7. Release** | README, `doctor`, PyInstaller build, CI on Windows, macOS and Linux | A clean machine reaches a working `doctor` using only the README. One opt-in test, `TUBEVAULT_LIVE=1`, archives one Creative Commons video the user supplies. |

### 11.1 Mocking strategy
Use both layers:
1. **`FakeRunner`**, in memory, for most tests. It replays scripted lines and exit codes.
2. **Fake executables**, `tests/fakes/fake_ytdlp.py` and `fake_ffmpeg.py`, run through `sys.executable`. Use them where real pipes, signals and process trees matter: T07 to T09.

The clock, sleep, disk-usage function and ID generator are injected. No test sleeps for more than one second. Block sockets in the test suite by default.

```python
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True)
class Line:
    stream: Literal["stdout", "stderr"]
    text: str


class RunningProcess(Protocol):
    pid: int

    def lines(self) -> Iterator[Line]: ...
    def stop(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class ProcessRunner(Protocol):
    def start(
        self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]
    ) -> RunningProcess: ...


@dataclass
class FakeProcess:
    script: Sequence[Line]
    exit_code: int = 0
    pid: int = 4242
    stopped: bool = False

    def lines(self) -> Iterator[Line]:
        for line in self.script:
            if self.stopped:
                return
            yield line

    def stop(self) -> None:
        self.stopped = True

    def wait(self, timeout: float | None = None) -> int:
        return 1 if self.stopped else self.exit_code


@dataclass
class FakeRunner:
    processes: list[FakeProcess]
    calls: list[list[str]] = field(default_factory=list)

    def start(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]) -> FakeProcess:
        assert "SIM_API_KEY" not in env
        self.calls.append(list(argv))
        return self.processes.pop(0)
```

### 11.2 Required tests

| ID | Test |
|---|---|
| T01 | The download argument list equals the §4.4 list exactly, for every preset and container |
| T02 | Progress lines on stdout and post-processing lines on stderr both become typed events |
| T03 | JSON with missing `eta`, `speed` or `total_bytes` parses; the bar becomes indeterminate |
| T04 | Two streams, 90 MB then 10 MB, give a progress value that never decreases and ends at 100 |
| T05 | Malformed, truncated and non-UTF-8 lines are logged and do not fail the job |
| T06 | Each row in the §8 table maps its fixture text to the right code, action and retry count |
| T07 | A child that writes 1 MB to stderr while stdout is open does not deadlock |
| T08 | `stop()` ends the child and its grandchild. On POSIX the first signal is SIGINT. |
| T09 | A child that ignores SIGINT is escalated and gone within the limit |
| T10 | Missing, crashing and hanging binaries give the correct health state in under 11 seconds of fake time |
| T11 | A yt-dlp update with a bad checksum, or one that fails `--version`, leaves the old binary working |
| T12 | Loudness JSON is read from noisy stderr; `-inf` skips pass 2; `dynamic` is recorded as reported |
| T13 | No rights basis means the download command is never started: `FakeRunner.calls` contains only the probe |
| T14 | An unknown license, a Standard license and an empty public-domain reason all stop at `needs_review` |
| T15 | Pause keeps the `.part` file; resume starts a new process with `--continue` on the same staging path |
| T16 | Cancel in each stage before `finalize` removes that job's staging folder and nothing else |
| T17 | A staging path that is a symlink to an outside folder is never deleted through |
| T18 | Low disk at preflight starts nothing. Low disk mid-download pauses all jobs and keeps partials. |
| T19 | A 429 pauses every job in the queue. The waits are 15, 30 and 60 minutes on a fake clock. |
| T20 | Missing ffmpeg holds the job before any download process starts |
| T21 | A crash between the file move and the database commit recovers to one completed item |
| T22 | A reused PID with a different creation time is never killed |
| T23 | Adding the same video and format twice creates one job; a different format is allowed |
| T24 | Re-exporting a note leaves the user's own text byte-identical; broken markers leave the file unchanged |
| T25 | For every state, card buttons match the §6.3 matrix |
| T26 | Add is disabled, with a reason, for an invalid URL, missing yt-dlp or an unacknowledged notice |
| T27 | A title containing `<b>` or `<img>` shows as literal text |
| T28 | Pause shows "Pausing..." until the engine event arrives, then "Resume" |
| T29 | The status bar updates on health, disk and queue events and turns red below the reserve |
| T30 | A full keyboard-only pass: add a URL, open the log, pause, resume, cancel |
| T31 | The Sim request has the right URL, headers and body, with no local path in the payload |
| T32 | A timeout followed by a 409 sends the same `X-Run-Id` twice and never creates a new one |
| T33 | Each response in the §9 table leads to the listed state and attempt count |
| T34 | The Sim key is absent from logs, the database, settings, `repr()` output and child environments |
| T35 | With Sim down or disabled, the job still reaches `completed` |

## 12. Definition of done
- All phases are accepted, with test output shown. Coverage is at least 90% for `domain/` and `engine/`, and 80% overall excluding `gui/`.
- Every mockup element in §6 exists, is wired to real state and has a test. There are no placeholder buttons, `TODO`s or swallowed exceptions.
- Every failure in §8 has a test and a message that says what happened and what to do next.
- The final report lists what was tested on which operating system, what was not tested, and known limitations.

Begin with §0.
