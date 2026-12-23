"""Adding videos, and the rights policy that decides whether they may be downloaded."""

from __future__ import annotations

import pytest

from fakes.tools import metadata
from fakes.world import A, B, C, World, link
from tubevault.domain.errors import ErrorCode
from tubevault.domain.models import (
    BatchKind,
    Container,
    FormatKey,
    JobOptions,
    JobState,
    LoudnessPreset,
    RightsBasis,
)
from tubevault.engine.service import AddStatus, Refused

OPTIONS = JobOptions()


def test_a_video_goes_from_link_to_library(world: World) -> None:
    job = world.add(loudness_preset="r128")
    world.run()
    assert world.state(job) is JobState.COMPLETED
    assert world.codes(job) == ["ADDED", "RIGHTS_FOUND", "STARTED", "COMPLETED"]
    assert world.tools.steps() == [
        *("probe", "download"),
        *("inspect", "measure", "normalize", "inspect"),
    ]
    [item] = world.items()
    assert world.service.media_path(item).read_bytes() == b"media AAAAAAAAAAA normalized"
    assert item.rel_path == "Example Channel/2026-01-15 - Lecture AAAAAAAAAAA [AAAAAAAAAAA].mkv"
    assert (item.height, item.vcodec, item.acodec) == (1080, "h264", "aac")
    assert item.loudness is not None
    assert (item.loudness.status, item.loudness.mode) == ("applied", "linear")
    assert item.vault_status == "written"
    assert not world.staging(job).exists()
    assert world.service.count_archive(world.query()) == 1
    assert any("@@FILE@@" in line for line in world.service.read_log(job.id))


@pytest.mark.parametrize("license_text", ["Standard YouTube License", None, "Some new license"])
def test_t13_without_a_rights_basis_no_download_starts(
    world: World, license_text: str | None
) -> None:
    world.tools.videos[A] = metadata(A, license=license_text)
    job = world.add()
    world.run()
    assert world.state(job) is JobState.NEEDS_REVIEW
    assert world.tools.steps() == ["probe"]


@pytest.mark.parametrize(
    ("license_text", "reason"),
    [
        ("Some new license", None),
        (None, None),
        ("Standard YouTube License", None),
        (None, ""),
        (None, "   "),
    ],
)
def test_t14_unclear_rights_stop_at_review(
    world: World, license_text: str | None, reason: str | None
) -> None:
    world.tools.videos[A] = metadata(A, license=license_text)
    job = world.job(world.add(public_domain_reason=reason))
    world.run()
    job = world.job(job)
    assert (job.state, job.error_code) == (JobState.NEEDS_REVIEW, ErrorCode.RIGHTS_REQUIRED)
    with pytest.raises(Refused):
        world.service.set_rights(job.id, RightsBasis.PUBLIC_DOMAIN, reason)
    world.run()
    assert world.state(job) is JobState.NEEDS_REVIEW
    assert world.tools.steps() == ["probe"]


def test_a_reviewed_video_is_downloaded(world: World) -> None:
    world.tools.videos[A] = metadata(A, license=None)
    job = world.add()
    world.run()
    reason = "Published by NASA, a US government agency"
    job = world.service.set_rights(job.id, RightsBasis.PUBLIC_DOMAIN, reason)
    assert (job.state, job.rights_evidence, job.error_code) == (JobState.QUEUED, reason, None)
    world.run()
    assert world.items()[0].rights_evidence == reason
    with pytest.raises(Refused, match="not waiting for a rights review"):
        world.service.set_rights(job.id, RightsBasis.PUBLIC_DOMAIN, reason)


def test_own_channels_and_public_domain_reasons_need_no_review(world: World) -> None:
    channel = "UC" + "x" * 22
    world.tools.videos |= {A: metadata(A, license=None), B: metadata(B, license=None)}
    public = world.add(A, public_domain_reason="Published by NASA")
    world.tick()
    world.configure(own_channel_ids=[channel])
    own = world.add(B)
    world.run()
    assert world.job(public).rights_basis is RightsBasis.PUBLIC_DOMAIN
    assert world.job(own).rights_basis is RightsBasis.OWN_UPLOAD
    assert len(world.items()) == 2


def test_t23_the_same_choice_is_added_once(world: World) -> None:
    first = world.service.add_url(link(A), OPTIONS)
    again = world.service.add_url("https://youtu.be/" + A, OPTIONS)
    assert first.job is not None
    assert again.job is not None
    assert (again.status, again.job.id) == (AddStatus.DUPLICATE, first.job.id)
    other = world.service.add_url(link(A), JobOptions(format_key=FormatKey.A_M4A))
    assert other.status is AddStatus.CREATED
    assert len(world.jobs()) == 2
    world.run()
    archived = world.service.add_url(link(A), OPTIONS)
    assert archived.status is AddStatus.ARCHIVED
    assert archived.item is not None
    assert archived.item.job_id == first.job.id
    assert len(world.jobs()) == 2
    name = "2026-01-15 - Lecture AAAAAAAAAAA [AAAAAAAAAAA]"
    assert [path.name for path in world.media()] == [f"{name} (a_m4a).m4a", f"{name}.mkv"]


def test_a_batch_skips_bad_lines_and_known_videos(world: World) -> None:
    known = world.add(A)
    result = world.service.add_batch(
        [link(A), "https://youtube.com.evil.example/watch?v=" + B, link(B), link(B), link(C)],
        OPTIONS,
    )
    assert result.batch is not None
    assert result.batch.kind is BatchKind.BATCH
    statuses = [line.result.status if line.result else None for line in result.lines]
    assert statuses == [
        AddStatus.DUPLICATE,
        None,
        AddStatus.CREATED,
        AddStatus.DUPLICATE,
        AddStatus.CREATED,
    ]
    assert result.lines[1].error
    assert world.job(known).batch_id is None
    assert [job.batch_id for job in world.jobs()].count(result.batch.id) == 2


def test_a_batch_with_nothing_new_is_not_saved(world: World) -> None:
    world.add(A)
    playlist = "https://www.youtube.com/playlist?list=PL" + "x" * 32
    result = world.service.add_batch([link(A), "nonsense", playlist], OPTIONS)
    assert result.batch is None
    assert [bool(line.error) for line in result.lines] == [False, True, True]


def test_a_playlist_is_previewed_and_then_added(world: World) -> None:
    world.tools.playlist = {
        "title": "Course",
        "entries": [{"id": A, "title": "One"}, {"id": B, "title": "Two"}],
    }
    url = "https://www.youtube.com/playlist?list=PL" + "x" * 32
    preview = world.service.expand_playlist(url)
    assert world.jobs() == []
    with pytest.raises(Refused, match="playlist"):
        world.service.add_url(url, OPTIONS)
    result = world.service.add_batch([link(A), link(B)], OPTIONS, playlist=preview)
    assert result.batch is not None
    assert (result.batch.kind, result.batch.title) == (BatchKind.PLAYLIST, "Course")
    assert result.batch.source_url == url


def test_a_playlist_preview_explains_problems(world: World) -> None:
    url = "https://www.youtube.com/playlist?list=PL" + "x" * 32
    with pytest.raises(Refused, match="does not name a playlist"):
        world.service.expand_playlist(link(A))
    world.tools.fail("playlist", "ERROR: HTTP Error 429: Too Many Requests")
    with pytest.raises(Refused) as caught:
        world.service.expand_playlist(url)
    assert caught.value.code is ErrorCode.RATE_LIMITED
    assert world.service.queue_status.code is ErrorCode.RATE_LIMITED
    calls = len(world.tools.calls)
    with pytest.raises(Refused):
        world.service.expand_playlist(url)
    assert len(world.tools.calls) == calls, "YouTube was contacted during a wait"


def test_a_playlist_preview_needs_yt_dlp(world: World) -> None:
    world.tools.installed.discard("yt-dlp")
    with pytest.raises(Refused) as caught:
        world.service.expand_playlist("https://www.youtube.com/playlist?list=PL" + "x" * 32)
    assert caught.value.code is ErrorCode.YTDLP_MISSING


@pytest.mark.parametrize("url", ["", "nonsense", "https://example.com/watch?v=" + A])
def test_a_bad_link_is_refused(world: World, url: str) -> None:
    with pytest.raises(Refused):
        world.service.add_url(url, OPTIONS)
    assert world.jobs() == []


def test_a_container_that_does_not_fit_is_refused(world: World) -> None:
    options = JobOptions(format_key=FormatKey.A_M4A, container=Container.MKV)
    with pytest.raises(Refused):
        world.service.add_url(link(A), options)
    with pytest.raises(Refused):
        world.service.add_batch([link(A)], options)


def test_live_streams_are_not_downloaded(world: World) -> None:
    world.tools.videos[A] = metadata(A, live_status="is_live")
    job = world.add()
    world.run()
    assert world.job(job).error_code == ErrorCode.LIVE_NOT_SUPPORTED
    assert world.tools.steps() == ["probe"]


def test_volume_is_left_alone_when_asked(world: World) -> None:
    world.add(loudness_preset=LoudnessPreset.OFF)
    world.run()
    [item] = world.items()
    assert item.loudness is not None
    assert item.loudness.status == "off"
    assert world.tools.steps() == ["probe", "download", "inspect"]


def test_an_unknown_job_is_refused(world: World) -> None:
    for act in (world.service.get_job, world.service.pause, world.service.read_log):
        with pytest.raises(Refused, match="no job"):
            act("00000000-0000-4000-8000-000000000000")
