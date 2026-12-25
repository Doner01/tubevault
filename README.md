# TubeVault

A local-first archiver for YouTube videos you are allowed to keep: your own uploads,
Creative Commons videos, and public-domain videos you explicitly declare.

New here? Start with the [user guide](docs/USER_GUIDE.md). To work on the code, read
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The full specification is in
[docs/SPEC.md](docs/SPEC.md), and documented deviations/interpretations are in
[docs/GATE.md](docs/GATE.md).

> **Important:** A rights basis covers copyright only. YouTube's Terms of Service separately
> restrict downloading and automated access unless the service or YouTube permits it.
> TubeVault never claims that a download is legal or compliant.

There are two ways to get TubeVault: the [Windows installer](#install-on-windows) (no Python
needed), or [running it from source](#run-from-source-clean-machine-to-working-doctor) on
Windows, macOS or Linux.

## Install on Windows

1. Download `TubeVault-Setup-<version>.exe` from
   <https://github.com/Doner01/tubevault/releases/latest> and run it. It installs for your user
   only (no administrator rights) into `%LOCALAPPDATA%\Programs\TubeVault` and adds TubeVault to
   the Start menu. The installer is not code-signed, so Windows SmartScreen may show
   "Windows protected your PC": choose **More info → Run anyway**.
2. Install the two programs TubeVault needs but does not contain, then open a new terminal:

   ```powershell
   winget install Gyan.FFmpeg
   winget install DenoLand.Deno
   ```

3. Start TubeVault from the Start menu. On the first start it shows the
   [terms notice](#the-terms-notice). Open **Settings & Engines** and press **Install** next to
   yt-dlp to fetch it (the button is called **Update** once yt-dlp is there). The same page
   shows whether all four programs are ready.

Releases after 0.1.0 also contain `SHA256SUMS.txt`. To check a download, compare the line for
your file with the output of:

```powershell
Get-FileHash .\TubeVault-Setup-*.exe -Algorithm SHA256
```

### The two programs in the installed folder

| Program | Use |
|---|---|
| `tubevault-gui.exe` | The desktop window. This is what the Start menu opens. It has no console, so it prints nothing. |
| `tubevault.exe` | The command line: every command in [Everyday usage](#everyday-usage), and `tubevault.exe gui` also opens the window. |

The installer does not add the folder to `PATH`. Call the command line by its full path, and use
it in place of `uv run tubevault` in the commands below:

```powershell
& "$env:LOCALAPPDATA\Programs\TubeVault\tubevault.exe" doctor
```

### Other downloads

- `TubeVault-windows-<version>-portable.zip`: the same two programs without an installer.
  Extract it into a folder of its own (the files are at the top level of the zip).
- `TubeVault-macos-<version>.tar.gz` and `TubeVault-linux-<version>.tar.gz`: unpack and run
  `tubevault/tubevault-gui` or `tubevault/tubevault`. These builds are made and smoke-tested by
  GitHub Actions and are not signed, so macOS asks before it opens them.

All downloads keep their settings and database in the same per-user folder (see
[Where your files are](#where-your-files-are)), not beside the program.

## Run from source (clean machine to working `doctor`)

### 1. Get the source and install `uv`

```text
git clone https://github.com/Doner01/tubevault.git
cd tubevault
```

(No Git? `winget install Git.Git` on Windows, or download the source zip from the releases page.)

- **Windows (PowerShell):** `winget install astral-sh.uv`
- **macOS:** `brew install uv`
- **Linux:** follow <https://docs.astral.sh/uv/getting-started/installation/>

Open a new terminal in the `tubevault` folder and install the Python dependencies (`uv` fetches
Python 3.12+ if needed):

```text
uv sync --locked
```

### 2. Install external tools
TubeVault calls `yt-dlp`, `ffmpeg`, `ffprobe`, and `deno` (2.3.0 or newer) as external programs:

| Tool | Windows | macOS | Linux |
|---|---|---|---|
| **yt-dlp** | `uv run tubevault doctor --update-ytdlp` | `uv run tubevault doctor --update-ytdlp` | `uv run tubevault doctor --update-ytdlp` |
| **ffmpeg / ffprobe** | `winget install Gyan.FFmpeg` | `brew install ffmpeg` | Distro package manager or <https://ffmpeg.org/download.html> |
| **Deno (≥ 2.3.0)** | `winget install DenoLand.Deno` | `brew install deno` | <https://docs.deno.com/runtime/getting_started/installation/> |

Open a new terminal after installing system tools so `PATH` picks them up, then verify:

```text
uv run tubevault doctor
```

`doctor` exits with `0` once all four programs are usable and free disk space is above your
configured reserve (default 5 GB), with `3` if a program is missing or unusable, and with `6` if
the disk is too full. If `yt-dlp` is missing or outdated, `doctor` prints the exact command to
install or update it (or use **Settings & Engines → Install/Update** in the GUI).

## Everyday usage

| Command | What it does |
|---|---|
| `uv run tubevault gui` | Open the desktop window |
| `uv run tubevault add URL` | Add a video to the queue |
| `uv run tubevault batch FILE` | Add every link in a text file (`#` starts a comment) |
| `uv run tubevault playlist URL` | Preview a playlist (`--select 1-5,8` or `--all` to add) |
| `uv run tubevault run` | Run the queue in this terminal (Ctrl+C pauses cleanly) |
| `uv run tubevault run --until-idle` | Run until the queue stops or needs attention |
| `uv run tubevault list` | Show the active queue (add `--state completed` for done items) |
| `uv run tubevault pause ID` | Also `resume`, `cancel`, `retry`, and `log [--follow]` |
| `uv run tubevault archive search TEXT` | Search archived videos (`--json` supported) |
| `uv run tubevault channels add ID` | Add a channel ID (`UC...`) you control |
| `uv run tubevault export` | Rebuild Study Vault notes and `archive.jsonl` (`--vault` / `--jsonl`) |
| `uv run tubevault sim set-key` | Optional: store a Sim API key in the OS keychain (hidden prompt) |
| `uv run tubevault sim test` | Optional: read-only check of Sim connectivity (`--json` supported) |

`add`, `batch` and `playlist` also take `--format`, `--container` and `--loudness`, and `add`
takes `--public-domain "REASON"` for one video you declare to be in the public domain. Every
command explains itself with `--help`.

Read commands and `doctor` support `--json` (data on stdout, messages on stderr). Exit codes:
`0` success, `1` unexpected error, `2` bad usage, `3` missing/broken dependency, `4` rights review
needed, `5` one or more jobs failed, `6` not enough disk space, `130` interrupted.

## The terms notice

TubeVault shows this once and remembers the date you confirmed it:

> TubeVault asks for a rights basis for every video. That covers copyright only. YouTube's Terms
> of Service separately restrict downloading and automated access unless the service or YouTube
> permits it.

The window shows it at the first start. The command line shows it before the first command that
adds or runs something (`add`, `batch`, `playlist`, `run`, `resume`, `retry`) and asks
"Have you read and understood this?". It must be answered once in a real terminal: in a script
or a pipe the command stops with exit code `2` until you have done so.

## Where your files are

| What | Where |
|---|---|
| Archived videos | `Videos/TubeVault` in your home folder (`%USERPROFILE%\Videos\TubeVault`), one folder per channel. Change it in **Settings & Engines**. |
| Study Vault notes and `archive.jsonl` | Inside that library folder (`Study Vault/`, `archive.jsonl`) |
| Settings, database, the downloaded `yt-dlp`, logs, thumbnail cache | Windows: `%LOCALAPPDATA%\TubeVault` (`settings.json`, `tubevault.db`, `bin\`, `Logs\`, `Cache\`). macOS and Linux: the usual per-user application folders. |

`tubevault doctor --json` prints the exact `library_dir`, `settings_file` and `log_dir` on your
machine. The installed app and a source checkout use the same folders, so they share one queue
and one library.

## Updating

- **Installed app:** close TubeVault, download the newer `TubeVault-Setup-<version>.exe` and run
  it. It installs over the old version. Your library, settings, queue and database are not in the
  program folder and are kept.
- **Portable zip or tarball:** delete the old program folder and extract the new one.
- **From source:** `git pull`, then `uv sync --locked`.
- **yt-dlp** is updated separately, and more often: **Settings & Engines → Install/Update**, or
  `uv run tubevault doctor --update-ytdlp`.

## Uninstalling

Windows: **Settings → Apps → Installed apps → TubeVault → Uninstall**. This removes the program
only. To remove everything, also delete:

- your library folder (the archived videos, Study Vault and `archive.jsonl`), if you no longer
  want them;
- `%LOCALAPPDATA%\TubeVault` (settings, database, logs, the downloaded `yt-dlp`);
- the saved Sim key, if you stored one: **Credential Manager → Windows Credentials →
  TubeVault**.

FFmpeg and Deno were installed separately (`winget uninstall Gyan.FFmpeg`,
`winget uninstall DenoLand.Deno`).

## Optional Sim hook

Sim is **off by default**. TubeVault runs completely locally without an account or API key.
If you enable Sim in **Settings & Engines**, completed archive metadata (never file paths, media
contents, logs, or `rights_evidence`) is sent asynchronously to your deployed Sim workflow.
Set `SIM_API_KEY` in the environment (takes precedence) or run `uv run tubevault sim set-key` to
save it in the OS keychain. If no secure OS keychain backend is available, only `SIM_API_KEY` is
supported.

## Tests and checks

```text
uv run ruff check .
uv run mypy
uv run pytest --cov=tubevault --cov-report=term-missing
```

Tests block sockets by default, never contact Sim, and use in-memory fakes for external programs
and the OS keychain. On headless Linux/CI, set `QT_QPA_PLATFORM=offscreen` when running GUI tests.

### Opt-in live test (`TUBEVAULT_LIVE=1`)

To archive one real Creative Commons YouTube video using your installed `yt-dlp`, `ffmpeg`,
`ffprobe`, and `deno`:

```powershell
# PowerShell
$env:TUBEVAULT_LIVE="1"
$env:TUBEVAULT_LIVE_URL="https://www.youtube.com/watch?v=<CC_VIDEO_ID>"
uv run pytest -m live
```

```bash
# macOS / Linux
TUBEVAULT_LIVE=1 TUBEVAULT_LIVE_URL="https://www.youtube.com/watch?v=<CC_VIDEO_ID>" uv run pytest -m live
```

## Build a standalone executable (PyInstaller)

```text
uv run pyinstaller --noconfirm --clean packaging/tubevault.spec
uv run python packaging/smoke_check.py dist/tubevault
```

The first command creates the folder `dist/tubevault` with two programs: `tubevault` (the command
line, `tubevault.exe` on Windows) and `tubevault-gui` (the window without a console). The second
checks that `--version` and `doctor --json` answer and that the window program starts. It shows
no window and uses an empty temporary profile, so your settings, queue and library are not used.

To build the Windows installer, install Inno Setup (`winget install JRSoftware.InnoSetup`) and
pass the version from `pyproject.toml`:

```text
iscc /DAppVersion=X.Y.Z packaging\tubevault.iss
```

## Releasing

1. Set the same version in `pyproject.toml` and `src/tubevault/__init__.py`, run `uv lock`, and
   push to `main`. Wait until the CI workflow is green.
2. Push the tag `vX.Y.Z` for that commit.

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs lint, mypy, all tests, the coverage
floors (80% overall, 90% for `domain` and for `engine`) and a smoke-tested PyInstaller build on
Windows, macOS and Linux. [.github/workflows/release.yml](.github/workflows/release.yml) runs all
of that again for the tag, stops if the tag is not `v` + the version in `pyproject.toml` or if
the built program reports another version, and only then publishes the installer, the portable
zip, the two tarballs and `SHA256SUMS.txt`.

## Repository layout

| Folder | Contents |
|---|---|
| `src/tubevault/domain` | Pure rules: states, rights, URLs, formats, error codes, Sim payloads |
| `src/tubevault/infra` | SQLite, files, process runner, binary resolver, yt-dlp/ffmpeg/Sim clients, secrets |
| `src/tubevault/engine` | Queue service, scheduler, pipeline, recovery, disk guard, Sim outbox worker |
| `src/tubevault/export` | `archive.jsonl` and Study Vault Markdown notes |
| `src/tubevault/cli` | Typer CLI (`tubevault`) |
| `src/tubevault/gui` | PySide6 desktop GUI |
| `packaging` | PyInstaller spec and entry points, Inno Setup script, smoke test of a build |
| `tests` | Unit, adapter, engine, CLI, GUI, and opt-in live tests |
