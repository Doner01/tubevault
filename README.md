# TubeVault

A local-first archiver for YouTube videos you are allowed to keep: your own uploads,
Creative Commons videos, and public-domain videos you explicitly declare.

**Status:** Phase 7 of 7 (Release). The full specification is in
[docs/SPEC.md](docs/SPEC.md), and documented deviations/interpretations are in
[docs/GATE.md](docs/GATE.md).

> **Important:** A rights basis covers copyright only. YouTube's Terms of Service separately
> restrict downloading and automated access unless the service or YouTube permits it.
> TubeVault never claims that a download is legal or compliant.

## Quick start (clean machine to working `doctor`)

### 1. Install `uv`
- **Windows (PowerShell):** `winget install astral-sh.uv`
- **macOS:** `brew install uv`
- **Linux:** follow <https://docs.astral.sh/uv/getting-started/installation/>

Open a new terminal in this folder and install Python dependencies (`uv` fetches Python 3.12+ if
needed):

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
configured reserve (default 5 GB). If `yt-dlp` is missing or outdated, `doctor` prints the
exact command to install or update it (or use **Settings & Engines → Install/Update** in the GUI).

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

Read commands and `doctor` support `--json` (data on stdout, messages on stderr). Exit codes:
`0` success, `1` unexpected error, `2` bad usage, `3` missing/broken dependency, `4` rights review
needed, `5` one or more jobs failed, `6` not enough disk space, `130` interrupted.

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
```

This creates `dist/tubevault/tubevault.exe` (Windows) or `dist/tubevault/tubevault` (macOS/Linux),
which supports both CLI commands (`doctor`, `add`, `run`, ...) and the desktop window (`gui`).
GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs lint, mypy, tests, and
PyInstaller builds on Windows, macOS, and Linux.

## Windows installer

Download and run the latest `TubeVault-Setup-<version>.exe` from
<https://github.com/Doner01/tubevault/releases/latest>. The installer adds TubeVault to your
Start menu. You will still need FFmpeg and Deno; install or update yt-dlp from **Settings &
Engines** in the app.

## Repository layout

| Folder | Contents |
|---|---|
| `src/tubevault/domain` | Pure rules: states, rights, URLs, formats, error codes, Sim payloads |
| `src/tubevault/infra` | SQLite, files, process runner, binary resolver, yt-dlp/ffmpeg/Sim clients, secrets |
| `src/tubevault/engine` | Queue service, scheduler, pipeline, recovery, disk guard, Sim outbox worker |
| `src/tubevault/export` | `archive.jsonl` and Study Vault Markdown notes |
| `src/tubevault/cli` | Typer CLI (`tubevault`) |
| `src/tubevault/gui` | PySide6 desktop GUI |
| `packaging` | PyInstaller entry point and spec |
| `tests` | Unit, adapter, engine, CLI, GUI, and opt-in live tests |
