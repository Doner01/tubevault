# Gate: questions and deviations

No blocking questions.

## Deviations from SPEC.md

1. **`failed` may also go to `probing`.** Section 5.1 sends a retried job from `failed` to
   `queued`. Section 5.2 rejects `queued` without a rights basis, and a job that failed while
   its metadata was being read has none. SQLite reports `CHECK constraint failed`. So a failed
   job without a rights basis is retried from `probing`. With one, it goes to `queued`.
2. **File names may need the loudness preset.** Section 5.2 allows the same video and
   format to be archived twice with different loudness. Section 5.4 only adds `format_key` to
   the name, so both would get the same path. The loudness preset is added when names collide.
3. **`RunningProcess` also has `kill()`.** Section 11.1 lists only `stop()`, which can take 11
   seconds before it forces a program to end. T10 needs a hanging version check to finish in
   under 11 seconds in total, so that check uses `kill()`.

## Interpretations

- yt-dlp often prints a warning for a problem it then works around. Only its `ERROR:` lines
  decide an error code. A missing JavaScript runtime or a failed challenge is blamed only when
  the run also ended with no usable format.
- `UNKNOWN` gets one retry, but section 8 gives no delay. It uses 10 seconds.
- A job can't leave `probing` for `retry_wait`, so probe retries happen inside `probing`.
- yt-dlp's size estimate is ignored until the first fragment is done. Real output claimed 2,502
  bytes for a 301,399-byte file, which would have left the bar stuck at 33%.
- `@@FMTS@@` is an empty list when one file holds everything, and its sizes can be missing.
- The second loudness pass is also skipped when the measured levels are outside the range
  ffmpeg's `loudnorm` accepts.
- Time limits the spec does not give: metadata 120 seconds, playlist 600, ffprobe 60.
- Deno older than 2.3.0 is treated as broken.
- The yt-dlp updater follows redirects only to GitHub's own HTTPS hosts. Where yt-dlp
  publishes no build, such as 32-bit ARM Linux, it asks the user to install yt-dlp themselves.

### Engine (Phase 3)

- The queue engine reads video details itself, one video at a time, and with no gap between them.
  The gap setting counts from the last download's start or end.
- A finished step is recorded in the job's staging folder. After a restart the job continues from
  the last finished step, and a file that was being saved is recognised by its SHA-256.
- A clean exit leaves running jobs to the same recovery that follows a crash.
- When free space falls below half the reserve, waiting downloads are paused too, not only running
  ones. A job too big for the disk stays queued with `DISK_LOW`, and smaller ones may pass it.
- After three waits for a 429 (15, 30 and 60 minutes), a fourth one blocks the queue. Being
  offline works the same way with its own waits. Adding, resuming or retrying a video reopens it.
- A missing or broken tool found during a download gets one retry after 30 seconds.
- Staging of a failed job is kept so a retry can continue. It is deleted if the final file is
  rejected, is a duplicate, or the retry asks for another format.
- The library folder can't be changed while a job is running.
- A Study Vault note is named after its media file. Its `tags` are written once and then belong
  to the user. A missing upload date is left out of file names.
- The engine records nothing about the terms-of-service notice. The command line and the window
  must show it.
- Filling the Sim outbox is left to Phase 6, and thumbnails to Phase 5.

### Command line (Phase 4)

- `sim` is not there yet. It needs the Sim client (Phase 6), and section 12 forbids placeholders.
- A refusal without an error code ends with 2. Codes about yt-dlp, ffmpeg or Deno give 3, rights 4,
  disk space 6, and everything else 1.
- If several things are wrong, `run --until-idle` picks the first of: database error 1, missing
  program 3, disk 6 (also if the library folder can't be read), failed or blocked downloads 5, a
  video waiting for review 4. Only failures from this run count.
- `run` gives 1 if another process already runs the queue, and `export` gives 1 if it left a note
  alone.
- Without `--until-idle`, `run` waits for new videos until Ctrl+C.
- The notice about YouTube's terms is asked once in a terminal, before the first add, batch,
  playlist, run, resume or retry. Without a terminal those commands end with 2.
- `add URL --public-domain "reason"` answers every waiting review of that video. With a quality,
  file type or loudness option it is about that version only.
- `channels add` also approves waiting reviews of videos from that channel.
- `list` hides completed and cancelled videos unless `--state` asks for them.
- Options the spec doesn't have: `doctor --update-ytdlp`, `channels add --yes`, `log --tail`,
  `archive search --limit`, and the quality options on `batch`, `playlist` and `retry`.
- `playlist --json` only lists, and `log --json` can't be combined with `--follow`.
- `tubevault.log` is put aside as `.1` at startup when it is over 5 MB.

### Window (Phase 5)

- The Sim settings from section 6.4 come with the Sim client in Phase 6.
- Thumbnails are built from the video ID on `i.ytimg.com`, so no address from metadata is fetched.
- The queue is read again every 2 seconds, so changes made by the command line appear.
- Relocate accepts only an unchanged file inside the library (same size and SHA-256).
- Removing an archive entry keeps its study note, which may hold the user's own text.
- Cards also have keys: P pauses or resumes, Delete cancels, L opens the log, Up and Down move
  between cards and Alt with them reorders.

### Sim hook (Phase 6)

- `tubevault sim test` calls `GET /api/v2/workflows/{workflow_id}/runs?limit=1` so it checks both
  the API key and workflow readability without executing the workflow.
- `tubevault sim set-key` ends with exit code 3 when no secure OS keychain backend is available,
  and 2 when run outside a terminal, passed an argument, or given an empty key.
- A Sim delivery runs in a scheduler helper thread and never blocks downloads or keeps
  `run --until-idle` waiting.
- Polling starts its 1-hour limit when `202` is received (falling back to `created_at` after a
  restart so polling stays bounded without changing schema version 1).
- Re-sending an `uncertain` delivery keeps the same `run_id` (`tubevault-<archive_item_id>`) and
  requires confirmation that it may run twice; a second consecutive timeout also ends in
  `uncertain` rather than retrying indefinitely.
- `SimSettings.input_map` rejects renaming two fields to the same outgoing key name.

### Release (Phase 7)

- `doctor` prints an informational `sim` line (`off` or `on`, with key source only) and adds
  optional `sim_enabled` and `sim_key_source` fields to `DoctorOut`.
- PyInstaller (`packaging/tubevault.spec`) builds one `--onedir` folder with two executables that
  share their libraries: `tubevault` (console; every CLI command and `tubevault gui`) and
  `tubevault-gui` (no console; what the Start-menu shortcut opens). It bundles the SQLite
  migrations, the GUI icons and the `keyring` backends, and excludes unused Qt
  WebEngine/QML/Quick/3D/PDF/Charts modules.
- `tests/live/test_live_archive.py` (`@pytest.mark.live`) is the only test allowed to use real
  sockets, and only when `TUBEVAULT_LIVE=1` is set alongside `TUBEVAULT_LIVE_URL`.
- GitHub Actions (`.github/workflows/ci.yml`) runs lint, mypy, non-GUI tests with coverage,
  offscreen GUI tests, and PyInstaller builds on Windows, macOS, and Linux, on Python 3.12 (the
  interpreter that 0.1.0 shipped). Coverage is measured without `gui/` and must be at least 80%
  overall and at least 90% for `domain/` and for `engine/` (SPEC section 12).
- Every build is checked by `packaging/smoke_check.py` in an empty temporary profile: `--version`,
  `doctor --json`, and a start of `tubevault-gui` on the offscreen Qt platform. The window counts
  as started when a second start exits with `0`, which it does only after it has reached the
  first one's single-instance server. Playing a file in the frozen media player is not tested.
- A release is made by pushing a tag `vX.Y.Z` (`.github/workflows/release.yml`). It first runs the
  whole CI workflow and stops unless the tag equals `v` + the version in `pyproject.toml` and the
  frozen `tubevault --version` reports the same version. It publishes
  `TubeVault-Setup-<version>.exe` (Inno Setup, `packaging/tubevault.iss`, per-user, unsigned),
  `TubeVault-windows-<version>-portable.zip`, `TubeVault-macos-<version>.tar.gz`,
  `TubeVault-linux-<version>.tar.gz` and `SHA256SUMS.txt`, and fails if one of them is missing.
  None of them is code-signed. Version 0.1.0 was published before these checks existed, while CI
  was failing on its commit, and has no checksum file.
- The installer replaces the program folder's `_internal` directory on an upgrade and never
  touches the library or the per-user data folder; uninstalling leaves both in place. The
  executables carry no Windows version resource (the installed version is shown by
  `tubevault --version` and in Windows' list of installed apps).
