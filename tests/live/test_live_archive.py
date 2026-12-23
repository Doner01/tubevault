"""Opt-in end-to-end test against YouTube with real yt-dlp, ffmpeg, ffprobe and Deno.

Run manually with:
    TUBEVAULT_LIVE=1 TUBEVAULT_LIVE_URL="https://www.youtube.com/watch?v=..." uv run pytest -m live
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from tubevault.domain.models import (
    ArchiveQuery,
    FormatKey,
    JobOptions,
    JobState,
    RightsBasis,
    VaultStatus,
)
from tubevault.engine.service import AddStatus, Service
from tubevault.infra.files import sha256_file
from tubevault.infra.paths import AppPaths

_TIMEOUT_S = 300


@pytest.mark.live
def test_live_archive_creative_commons_video(tmp_path: Path) -> None:
    if os.environ.get("TUBEVAULT_LIVE") != "1":
        pytest.skip("set TUBEVAULT_LIVE=1 and TUBEVAULT_LIVE_URL to run this live test")
    url = os.environ.get("TUBEVAULT_LIVE_URL", "").strip()
    if not url:
        pytest.fail("TUBEVAULT_LIVE_URL must point to a Creative Commons YouTube video")

    library = tmp_path / "library"
    paths = AppPaths(tmp_path / "config", tmp_path / "data", tmp_path / "cache", tmp_path / "logs")
    service = Service(paths, default_library=library)
    try:
        service.acknowledge_terms()
        health = service.check_health()
        programs = (health.ytdlp, health.ffmpeg, health.ffprobe, health.deno)
        assert all(program.usable for program in programs), health
        added = service.add_url(url, JobOptions(format_key=FormatKey.V480))
        assert added.status is AddStatus.CREATED
        assert added.job is not None
        job_id = added.job.id

        assert service.start()
        deadline = time.monotonic() + _TIMEOUT_S
        while time.monotonic() < deadline:
            job = service.get_job(job_id)
            if job.state in (JobState.COMPLETED, JobState.FAILED, JobState.NEEDS_REVIEW):
                break
            time.sleep(0.5)
        job = service.get_job(job_id)
        assert job.state is JobState.COMPLETED, f"ended in {job.state}: {job.error_code}"

        [item] = service.search_archive(ArchiveQuery())
        assert item.rights_basis is RightsBasis.CREATIVE_COMMONS
        media = service.media_path(item)
        assert media.is_file()
        assert media.stat().st_size == item.size_bytes
        assert sha256_file(media) == item.sha256

        jsonl_lines = (library / "archive.jsonl").read_text(encoding="utf-8").splitlines()
        assert any(json.loads(line)["id"] == item.id for line in jsonl_lines)

        note = service.note_path(item)
        assert note is not None
        assert note.is_file()
        assert item.vault_status is VaultStatus.WRITTEN
        assert "CC BY" in note.read_text(encoding="utf-8")
        assert service.list_outbox() == []
    finally:
        service.close()
