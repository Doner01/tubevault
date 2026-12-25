# TubeVault user guide

This guide is for someone who is new to TubeVault on Windows. It describes version 0.1.1. Read sections 1 to 4 first. The rest is there for when you need it.

## 1. What TubeVault is

TubeVault is a Windows app that saves YouTube videos you are allowed to keep. That means three kinds of video: your own uploads, videos with a Creative Commons license, and public-domain videos that you declare yourself. It keeps the saved videos in one folder, lets you search and play them, and writes a study note for each one.

What it will not do:

- It will not download a video that has no rights basis. A "rights basis" is the reason you may keep the video (one of the three kinds above).
- A video without one waits with the label "Needs review". It stays there until you give a reason, or you cancel it.
- There is no "download anyway" button, and no setting that turns this check off.

## 2. Install on Windows

1. Open <https://github.com/Doner01/tubevault/releases/latest>.
2. Download the file named `TubeVault-Setup-<version>.exe` and run it.
3. Follow the installer. It installs for your Windows account only, so it does not ask for an administrator password. A desktop icon is optional and is off unless you tick it.
4. Open **TubeVault** from the Start menu.

The program is put in `%LOCALAPPDATA%\Programs\TubeVault`. Type that into the File Explorer address bar to see it.

### The three helper programs

TubeVault does the organising. Three other programs do the technical work. TubeVault does not include them, so you get them once.

| Program | What it is for | How to get it |
| --- | --- | --- |
| yt-dlp | Reads a video's details and downloads it. | In TubeVault: **Settings & Engines**, yt-dlp row, **Install**. |
| ffmpeg (with ffprobe) | Joins picture and sound into one file, levels the volume, and checks the finished file. | In PowerShell: `winget install Gyan.FFmpeg` |
| Deno | Runs the small JavaScript check that YouTube requires. Version 2.3.0 or newer. | In PowerShell: `winget install DenoLand.Deno` |

Step by step:

1. In TubeVault, click **Settings & Engines** on the left. You see four rows: yt-dlp, ffmpeg, ffprobe and deno. Each row shows a status (ok, outdated, broken or missing), a version and where the file is.
2. On the yt-dlp row, press **Install**. TubeVault downloads the official yt-dlp release from GitHub, checks it, and keeps it in its own folder. Later the same button says **Update**.
3. Open PowerShell from the Start menu. Run `winget install Gyan.FFmpeg`. This one package contains both ffmpeg and ffprobe.
4. In the same PowerShell window, run `winget install DenoLand.Deno`.
5. Close TubeVault and open it again. All four rows should now say "ok".

Good to know:

- TubeVault never installs ffmpeg or Deno for you. The **How to install** button on those rows only shows the command to run.
- If you already have one of the programs somewhere else, press **Choose file** on its row and pick it.
- The bar at the bottom of the window also shows the yt-dlp and ffmpeg status. Click it to jump to **Settings & Engines**.

## 3. First start: the notice about YouTube's terms

The first time you open TubeVault, a small window called **Before you start** appears. It says:

> TubeVault asks for a rights basis for every video. That covers copyright only. YouTube's Terms of Service separately restrict downloading and automated access unless the service or YouTube permits it.

What this means in plain words:

- There are two separate questions. One is copyright: may you keep a copy of this video? The other is YouTube's own rules for using its site.
- TubeVault only helps with the first question. It asks for a rights basis and records it.
- TubeVault never says that a download is legal, and never says that YouTube allows it. That decision is yours. Read the terms and decide for yourself.

What to do:

1. Press **Read YouTube's Terms** if you want to open them (<https://www.youtube.com/t/terms>).
2. Tick **I have read and understood this**.
3. Press **Continue**. The button only works after you tick the box.

If you close the window without doing this, **Add to Queue** stays greyed out. Hover over it and it says "Read and accept the notice about YouTube's terms first." Press **Read the notice** at the top to open the notice again. You are asked only once.

## 4. Save your first video

The page you start on is **Active Queue**. The queue is the list of videos that are waiting or downloading.

1. Copy the link of a YouTube video from your browser. Video links, Shorts links, `youtu.be` links and playlist links work. The link must start with `https://`.
2. Click the box that says **Paste a YouTube link** and paste it.
3. Pick a **Quality**. The choices are Best available, Up to 2160p, Up to 1440p, Up to 1080p, Up to 720p, Up to 480p, and three sound-only choices: Audio, M4A; Audio, Opus; Audio, MP3. It starts on Up to 1080p. "Up to 1080p" means: 1080p if the video has it, otherwise the best below that.
4. Pick a **File type**: MKV or MP4. It starts on MKV. If you pick MP4 the app warns: "MP4 favors compatibility and may choose a lower resolution." For sound-only choices this picker is hidden.
5. Leave **Normalize loudness** ticked, or untick it (see below).
6. Press **Add to Queue**, or press Enter. A card for the video appears in the queue and the download starts by itself.

**What "Normalize loudness" does.** Some videos are quiet and some are loud. With the box ticked, ffmpeg measures the sound and then adjusts it to one standard level, so all your saved videos sound about equally loud. Only the sound is changed. The picture is copied untouched. It adds some time after the download. A video with no sound, or with silent sound, is saved without this step.

If **Add to Queue** is greyed out, hover over it to see why. Examples: "Enter a YouTube link.", "Only youtube.com and youtu.be links are supported.", "yt-dlp is missing or broken. See Settings & Engines."

Small messages can appear after you add a link. "Already archived" means you already saved this video with the same choices. "Already in the queue" means it is already waiting. Press **Open** on the message to go to it.

### What a card shows

Each card has a small picture, the length, the title, the channel, a rights label, a progress bar and one status line. The rights label is one of: "My upload", "CC BY", "Public domain (declared)", "Needs review", or "Rights not checked yet".

| Status line on the card | What it means | Buttons |
| --- | --- | --- |
| Reading video details | TubeVault is asking for the title, length and license. Nothing is downloaded yet. | **Cancel**. Pause is greyed out. |
| Waiting for a rights review | No rights basis was found. The video will not download until you give one. | **Review rights** (section 5), **Cancel**. |
| Waiting | The video is ready and waits for its turn. | **Pause**, **Cancel**. Drag the card to change its place. |
| Starting, Downloading, Merging, Measuring loudness, Normalizing loudness, Checking the file, Saving to the library | The video is being worked on. While downloading you also see the speed and the time left. | **Pause**, **Cancel**. Pause is greyed out during the last two steps, Cancel during the last one. |
| Paused | The download is stopped. The part already downloaded is kept. | **Resume**, **Cancel**. |
| Retrying in 0:45 | Something went wrong that often fixes itself, such as a lost connection. TubeVault tries again when the countdown ends. | **Retry now**, **Pause**, **Cancel**. |
| Failed: (a message) | The download stopped. The message says why. | **Retry**, **Dismiss**, and often one more button that fixes the cause (section 10). |
| Saved to the library | Finished. After about 3 seconds the card leaves the queue. The video is now in **Completed Archive**. | None. |

What the buttons do:

- **Pause** stops the download and keeps the part you already have. **Resume** continues from there.
- **Cancel** removes the video from the queue and deletes the part already downloaded. If more than 100 MB is downloaded, TubeVault asks first.
- **Dismiss** removes a failed video from the queue.
- **Log** opens a panel with everything that happened to this video. It has **Copy**, **Open file** and **Close**. Esc also closes it.

Keyboard shortcuts on a queue card. Click a card first, then press:

| Key | What it does |
| --- | --- |
| P | Pause or resume |
| Delete | Cancel (or dismiss a failed video) |
| L | Open the log |
| Up, Down | Move to the card above or below |
| Alt+Up, Alt+Down | Move a waiting card up or down in the queue |

## 5. "Needs review": giving a rights basis

When TubeVault has read a video's details, it looks for a rights basis in this order: is it from one of your channels, does YouTube list a Creative Commons license, did you declare it public domain. If none fits, the card says "Needs review" and waits.

Press **Review rights** on the card. The window shows the title, the channel, and the license YouTube lists ("License: ..." or "No license listed").

There are three rights bases. Two of them are buttons in this window. The third, Creative Commons, has no button because TubeVault reads it from YouTube by itself.

**1. My channel.** Use this for your own uploads.

- Example: you recorded your seminar talk and uploaded it to your own channel. Press **This is my channel**. TubeVault asks "Do you control the channel ...?" Answer **Yes** only if you do.
- The card label becomes "My upload". The channel is added to **My channels** in Settings, so your other uploads will not need a review.

**2. Creative Commons.** The uploader chose a license that allows reuse.

- Example: a lecture whose YouTube page lists "Creative Commons Attribution license (reuse allowed)". You do nothing. The card gets the label "CC BY" and goes straight to "Waiting".
- You cannot choose this yourself. If YouTube lists no Creative Commons license for the video, it is not available.
- This license requires you to credit the author when you reuse the video. TubeVault prepares that credit line for you (see **Copy attribution** in section 6).

**3. Public domain, with a reason.** Use this when the video is free of copyright and you can say why.

- Example: a newsreel from 1920. Type "Published in 1920" into the box **Why is it public domain? Reason or source**, then press **Public domain**. The button only works when the box is not empty.
- The card label becomes "Public domain (declared)". "Declared" means TubeVault did not check it. It stores your reason with the video. You are responsible for it being true.

If none of the three applies, press **Close** and then **Cancel** on the card. TubeVault will not save that video.

## 6. The other pages

The list on the left has five pages. A number in brackets, such as "Active Queue (2)", is a count. "(!)" after **Study Vault** or **Settings & Engines** means something there needs your attention.

### Completed Archive

This is the list of everything you saved. The columns are Title, Channel, Rights, Format, Size, Saved and Status.

- To search, type in **Search title or channel**. Two pickers, "All rights" and "All formats", narrow the list.
- **Play**: plays the selected video on the **Media Player** page.
- **Open folder**: opens the folder that holds the file.
- **Open note**: goes to the **Study Vault** page and shows this video's study note.
- **Copy attribution**: copies a credit line to the clipboard, for when you reuse or cite the video. Example: `"Intro to Graphs" by Example Channel, https://www.youtube.com/watch?v=AAAAAAAAAAA, licensed under CC BY.`
- **Relocate**: if you moved or renamed a file yourself, the Status column says "File missing" and this button switches on. Press it and pick the file in the **Find the file** window. The file must be inside the library folder, and it must be the same file that was saved.
- **Remove**: TubeVault asks two questions. First, whether to remove the entry from the archive. Second, "Also delete the video file from disk?" Answer No to keep the file. The study note is kept in both cases.

### Study Vault

A study note is a plain text file in Markdown format, one for each saved video. TubeVault fills it with the video's title, a source line, the chapters and the description. You add your own notes to it. The notes are in the `Study Vault` folder inside your library folder, with the same name as the video file but ending in `.md`.

- The page shows the list of notes and a preview of the selected one. The preview is read-only.
- **Open in editor** opens the note in the program Windows uses for `.md` files. Write there.
- **Re-export** writes TubeVault's part of the selected note again. **Re-export all** does it for every note.

Where to write your own notes so that a re-export keeps them:

- Each note contains two marker lines: `<!-- tubevault:begin -->` and `<!-- tubevault:end -->`. Everything between them belongs to TubeVault and is replaced on re-export. So is the block of properties at the very top of the file.
- Write below the second marker, under the headings `## My notes` and `## Questions to review`. That text is never touched.
- Do not delete or copy the marker lines. If they are missing or appear twice, TubeVault leaves your note alone, writes a fresh one beside it ending in `.new.md`, and marks the note "(needs attention)".

### Media Player

Choose a video in **Completed Archive** and press **Play**. The page has a play/pause button, a position slider, a volume slider and a speed picker (0.5x, 0.75x, 1x, 1.25x, 1.5x, 1.75x, 2x).

| Key | What it does |
| --- | --- |
| Space | Play or pause |
| Left | Go back 10 seconds |
| Right | Go forward 10 seconds |

If a file cannot be played, the page says so and offers **Open in system player**, which opens it in your usual video program.

### Settings & Engines

- The engine rows: yt-dlp, ffmpeg, ffprobe and deno, as described in section 2. yt-dlp shows "outdated" when its version is more than 60 days old. That is only a warning; press **Update**.
- **Library folder**: where videos are saved. Press **Choose folder** to change it. This is saved at once. It is refused while a download is running: "Pause running downloads before you change the library folder."
- **Default quality**, **Default file type**, **Loudness**: what the top bar starts with. Loudness has three choices: Off, EBU R128 (the standard level, and the default), and "Louder, for headphones and laptops".
- **Downloads at once**: 1 to 3. It starts at 1.
- **Disk space to keep free**: starts at 5 GB. TubeVault does not start a download that would leave less than this free. The card then says how much is needed, for example "Needs 7.2 GB free. 6.1 GB is free."
- **My channels**: the channels you said are yours. **Add channel** asks for the channel ID, which starts with `UC`. **Remove channel** takes one off the list.
- Press **Save settings** after changing the defaults, the number of downloads, or the disk space value.

## 7. Batch and playlists

Press **Batch/Playlist** in the top bar. The window **Add several videos** opens. It has two tabs. The videos are added with the quality, file type and loudness that are set in the top bar at that moment.

### Many links at once

1. Stay on the **Paste links** tab.
2. Paste your links, one per line.
3. Below, each link is checked and gets a word: "Valid", "Duplicate", or "Invalid:" with the reason.
4. Press **Add selected**.

### A playlist

1. Open the **Playlist** tab.
2. Paste the playlist link and press **Load**.
3. A list of the videos appears with their titles and lengths. Nothing is ticked at first.
4. Tick the videos you want. Above 50 ticked videos you get a warning that this will take a long time.
5. Press **Add selected**.

Shortcut: paste a playlist link into the top bar and press **Add to Queue**. The same window opens on the **Playlist** tab.

Rights are checked for every video separately after it is added. A playlist can therefore give you some videos that download and some that say "Needs review".

## 8. The command line

Everything above can also be done by typing commands. This part is optional.

The installer does not make `tubevault` a known command. In PowerShell, run this line once per window. After it, `tubevault` works in that window:

```powershell
Set-Alias tubevault "$env:LOCALAPPDATA\Programs\TubeVault\tubevault.exe"
```

If you run TubeVault from the source code instead, type `uv run tubevault` wherever this guide says `tubevault`.

Close the TubeVault window before you use `tubevault run`. Only one of them can run the queue at a time.

### A worked example

The lines without `PS>` are what TubeVault prints. Your versions, paths and titles will differ.

```text
PS> tubevault doctor
yt-dlp   ok  2026.12.12  C:\Users\you\AppData\Local\TubeVault\bin\yt-dlp.exe
ffmpeg   ok  8.0.1  C:\Users\you\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe
ffprobe  ok  8.0.1  C:\Users\you\AppData\Local\Microsoft\WinGet\Links\ffprobe.exe
deno     ok  2.5.0  C:\Users\you\AppData\Local\Microsoft\WinGet\Links\deno.exe
disk     ok: 500.0 GB free, 5.0 GB kept free
library  C:\Users\you\Videos\TubeVault
logs     C:\Users\you\AppData\Local\TubeVault\Logs
sim      off (key: not set)
Ready to download.

PS> tubevault add https://www.youtube.com/watch?v=AAAAAAAAAAA --format v720
1f0c2a9e  Added: AAAAAAAAAAA
Download with: tubevault run

PS> tubevault run --until-idle
1f0c2a9e  Downloading: Lecture 1
1f0c2a9e  Saved: Lecture 1
          C:\Users\you\Videos\TubeVault\Example Channel\2026-01-15 - Lecture 1 [AAAAAAAAAAA].mkv
1 saved, 0 failed, 0 need a rights review.

PS> tubevault list --state completed
1f0c2a9e  completed     Lecture 1

PS> tubevault archive search lecture
Lecture 1
    Example Channel, 1:40, v720, 48 MB
    C:\Users\you\Videos\TubeVault\Example Channel\2026-01-15 - Lecture 1 [AAAAAAAAAAA].mkv
1 found.

PS> tubevault export
archive.jsonl: 1 videos
Study notes: 1 of 1 written
```

What each command did:

1. `doctor` checks the helper programs and the free disk space. `tubevault doctor --update-ytdlp` installs or updates yt-dlp first.
2. `add` puts a video in the queue. It does not download yet. If you have not accepted the notice from section 3 yet, it prints the notice and asks "Have you read and understood this? [y/N]".
3. `run --until-idle` downloads what is in the queue and stops when nothing is left to do. Without `--until-idle` it keeps running until you press Ctrl+C.
4. `list` shows the queue. Finished videos are only shown with `--state completed`.
5. `archive search` looks for text in your saved videos.
6. `export` writes the study notes and the file `archive.jsonl` again. Your own text in the notes is kept.

More commands:

- Options for `add`: `--format` (best, v2160, v1440, v1080, v720, v480, a_m4a, a_opus, a_mp3), `--container` (mkv, mp4, m4a, opus, mp3), `--loudness` (off, r128, loud).
- Public domain: `tubevault add URL --public-domain "Published in 1920"`.
- Your own channel: `tubevault channels add ID`.
- Many links from a text file, one per line: `tubevault batch FILE`.
- A playlist: `tubevault playlist URL` lists the videos with numbers. Add some with `--select 1-5,8`, or all with `--all`.
- One video in the queue: `tubevault pause ID`, `resume ID`, `cancel ID`, `retry ID`, `log ID`. The ID is the short code at the start of each line that `list` prints.
- `tubevault --help` lists every command. `tubevault add --help` (and so on) shows the options of one command.

### Exit codes

An exit code is a number a command leaves behind when it ends. Scripts use it to see what happened. In PowerShell, `$LASTEXITCODE` shows the last one.

| Code | Meaning |
| --- | --- |
| 0 | Success |
| 1 | Unexpected error. Also: the window is already running the queue |
| 2 | The command was typed wrongly |
| 3 | A helper program is missing or broken |
| 4 | A video needs a rights review |
| 5 | One or more downloads failed |
| 6 | Not enough disk space |
| 130 | Stopped with Ctrl+C |

## 9. Where things are stored, and how to back up

| What | Where on Windows |
| --- | --- |
| Library folder (your videos) | `C:\Users\<you>\Videos\TubeVault`, unless you changed it in Settings |
| A saved video | `<library>\<channel>\<date> - <title> [<video id>].mkv` (or `.mp4`, `.m4a`, `.opus`, `.mp3`) |
| Study notes | `<library>\Study Vault` |
| `archive.jsonl` (a plain-text list of all saved videos) | `<library>\archive.jsonl` |
| Settings | `%LOCALAPPDATA%\TubeVault\settings.json` |
| Database (the queue and the archive list) | `%LOCALAPPDATA%\TubeVault\tubevault.db` |
| Logs | `%LOCALAPPDATA%\TubeVault\Logs`, with one file per download in `Logs\jobs` |
| TubeVault's copy of yt-dlp | `%LOCALAPPDATA%\TubeVault\bin` |

To back up:

1. Close TubeVault.
2. Copy the whole library folder to another drive. This has your videos and your notes.
3. Copy the folder `%LOCALAPPDATA%\TubeVault` as well. The two files that matter most are `tubevault.db` and `settings.json`.

To restore, close TubeVault and copy both folders back to the same places.

## 10. When something goes wrong

The message appears on the card after "Failed:", or in a bar above the queue. The **Log** button on a card shows the details.

| Problem | What you see | What to do |
| --- | --- | --- |
| yt-dlp is missing | "yt-dlp isn't installed. Install it to continue." Add to Queue is greyed out. | **Settings & Engines**, yt-dlp row, **Install**. Or `tubevault doctor --update-ytdlp`. |
| yt-dlp does not start | "yt-dlp doesn't start. Install it again." | The same as above. |
| yt-dlp is old | The row says "outdated". "yt-dlp may be out of date. Update it if downloads start failing." Downloads still run. | Press **Update** on the yt-dlp row. |
| YouTube changed something | "YouTube's player check could not be solved. Update yt-dlp and Deno, then retry." | Press **Update yt-dlp** on the card. Update Deno with `winget upgrade DenoLand.Deno`. Then press **Retry**. |
| ffmpeg is missing | "ffmpeg or ffprobe isn't installed. Install ffmpeg or choose its file." The download does not start. | Run `winget install Gyan.FFmpeg`, then restart TubeVault. Or press **Choose file** on the ffmpeg row. |
| Deno is missing | "YouTube needs a JavaScript runtime. Install Deno or choose its file." | Run `winget install DenoLand.Deno`, then restart TubeVault. Or press **Choose file** on the deno row. |
| Disk nearly full | "There is not enough free disk space. Free some space or change the folder." The bottom bar shows the free space with "getting low" or "below the reserve". | Delete files you do not need. Or press **Change folder** on the card: it opens **Settings & Engines**, where **Choose folder** lets you pick a drive with more room. |
| Too many requests | "YouTube is limiting requests. The queue is waiting; leave it for a while." The bar shows "Continues in ..." | Wait. The whole queue pauses for 15 minutes, then 30, then 60. Do not keep retrying. |
| YouTube asks for verification | "YouTube is asking for verification. Try again later." | Wait and try again later. TubeVault has no way around this. |
| No internet | "The connection failed. Check your internet connection." The card says "Retrying in ..." | Check your connection. TubeVault tries again after 10 seconds, 1 minute and 5 minutes, and keeps the part already downloaded. |
| Quality not available | "This video isn't available in the chosen quality. Choose another one." | Press **Choose quality** on the card. |
| Loudness step failed | "ffmpeg could not process the file. Retry, or save it without normalizing." | Press **Retry** or **Save without normalizing**. |
| Folder cannot be written | "The folder can't be written to. Close programs using it or choose another folder." | Close programs that use the folder. Or press **Choose folder** on the card and pick another library folder in **Settings & Engines**. |
| Private or removed video | "This video is private or restricted. If it is yours, download it in YouTube Studio." or "This video is no longer available. Check the link." | Check the link. For your own private video, use YouTube Studio. |
| Any other failed download | "Something unexpected went wrong. Open the log for details." | Press **Log** and read the last lines. Press **Retry**. If it fails again, press **Dismiss** and add the link again later. |

Two kinds of video are not supported. A live video can be tried again after the stream has ended and YouTube has processed it. A DRM-protected (copy-protected) video cannot be saved at all.

## 11. Update and uninstall

To update TubeVault:

1. Close TubeVault.
2. Download the newer `TubeVault-Setup-<version>.exe` from <https://github.com/Doner01/tubevault/releases/latest>.
3. Run it. It replaces the program. Your videos, notes, queue and settings stay as they are.

yt-dlp is updated separately, with the **Update** button on its row. It changes more often than TubeVault does.

To uninstall:

1. Close TubeVault.
2. Open Windows Settings, then Apps, then Installed apps (on Windows 10: Apps & features).
3. Find TubeVault and choose Uninstall.

Uninstalling removes the program only. It leaves these behind:

- Your library folder, with all videos and study notes.
- The folder `%LOCALAPPDATA%\TubeVault`, with your settings, the database, the logs and TubeVault's copy of yt-dlp.
- ffmpeg and Deno, which you installed separately.
- A Sim API key, if you saved one.

Delete those yourself if you no longer want them. If you install TubeVault again later and they are still there, it carries on with them.

## 12. The optional Sim hook

Sim is an outside workflow service. TubeVault can tell it when a video has been saved.

- It is off by default. Nothing is sent unless you tick **Send completed archive notifications to Sim** in **Settings & Engines**, enter a **Workflow ID** and save an API key.
- What is sent for each saved video: event, video_id, url, title, channel, duration_s, rights_basis, license, description (first 4000 characters) and completed_at. You can untick single fields.
- What is never sent: file paths, file contents, logs, and the rights evidence (for example the reason you typed for a public-domain video).
- The API key is kept in the Windows credential store (the app calls it the keychain), not in the settings file. Save it with **Save key**, or with `tubevault sim set-key`.
- If Sim cannot be reached, your download is not affected. **Test connection** checks the setup without sending a video.
