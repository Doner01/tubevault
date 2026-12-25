# Changelog

## 0.1.1

A review release. Nothing was added that changes what TubeVault is for; it fixes problems found
by reading the whole program against `docs/SPEC.md`. Every behaviour fix came with a test that
failed before it.

### Window
- New look: one sidebar panel with a clear selected item, rights and engine status as labelled
  pills, section headings in Settings, hover, pressed and disabled states for every button, and
  themed check boxes, arrows and scroll bars. The colours of the specification are unchanged.
- An app icon in the title bar, the taskbar and on the two Windows programs.
- A window opened while `tubevault run` was running in a terminal now takes over the queue by
  itself once that command ends. Before, downloads never started until the window was restarted.
- Settings: "Choose folder" and "Choose file" no longer discard edits that were not saved yet,
  and saving no longer overwrites a change another TubeVault process made meanwhile.
- A download the app paused itself says why ("Paused: ..."). One you paused says "Paused".
- Slow work (reading logs and notes, opening folders) no longer runs on the window's own thread,
  a double click can no longer run an action twice, and nothing is delivered after the window
  has closed.
- At 1100 px with the log drawer open, the link field moves to its own line instead of
  shrinking to 100 px.

### Queue engine
- A pause or cancel sent from another process is no longer lost when the job changes state or
  ends within the same half second.
- Two formats of one video that finish together can no longer pick the same file name.
- "Retry now" at an unlucky moment no longer stops the whole queue until a restart.
- An unexpected error from the Sim client no longer leaves a delivery stuck in "sending".
- Removing or relocating an archive entry that is already gone gives a plain message.
- With 500 queued jobs, an idle tick during the gap between downloads reads far less from the
  database.

### Safety
- On Windows, a program named `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe` or `deno.exe` in the
  current folder is no longer picked up. Only `PATH`, the app's own copy and the configured
  path are used.
- A finished file is never moved over a file that appeared after the name was chosen.
- File names count UTF-16 units, so names with emoji stay inside the Windows path limit.
- A Sim API key with characters that cannot be sent is refused with a message instead of an
  error, an absurd `Retry-After` is capped at 24 hours, and one more key format is redacted.
- The key store library is loaded only when a key is needed, which makes every command start
  faster.

### Release
- A release runs lint, types, all tests, the coverage floors (90% for `domain` and `engine`,
  80% overall without the window) and a start of both frozen programs on Windows, macOS and
  Linux before anything is built for publishing. 0.1.0 was published without that.
- A tag that does not match the version in `pyproject.toml` fails the release.
- Releases contain `SHA256SUMS.txt`.
- The installer removes the previous version's program files on an upgrade. The library, the
  settings and the database are stored elsewhere and are kept.

### Documents
- `docs/USER_GUIDE.md`: a step-by-step guide for a new user.
- `docs/ARCHITECTURE.md`: how the program is built, for someone who wants to change it.
- The README starts with the installer.

### Known limits
- Tested on Windows 11 with Python 3.14 locally, and by CI on Windows, macOS and Linux with
  Python 3.12. The window was checked in hidden-window screenshots, not by hand on a screen.
- The opt-in live test (`TUBEVAULT_LIVE=1`) needs a Creative Commons video supplied by the user
  and was not run for this release.
- The installer does not add `tubevault` to `PATH`; the README and the user guide show the
  full path.
- Design points found by the review and left for later, unchanged: some rules exist in both
  the command line and the window, and `settings.json` has no version number.
