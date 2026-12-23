from __future__ import annotations

from tubevault.domain.progress import DownloadProgress

MB = 1_000_000


def test_t04_two_streams_never_go_backward_and_end_at_100() -> None:
    progress = DownloadProgress()
    progress.expect({"137": 90 * MB, "140": 10 * MB})
    seen: list[float] = []
    for format_id, size in (("137", 90), ("140", 10)):
        for done in range(0, size + 1, 5):
            report = progress.update(format_id, downloaded=done * MB, total=None)
            assert report.percent is not None
            seen.append(report.percent)
        progress.update(format_id, downloaded=size * MB, total=size * MB, finished=True)
    final = progress.update("140", downloaded=10 * MB, total=10 * MB, finished=True)
    assert seen == sorted(seen)
    assert 89 < seen[18] < 91
    assert final.percent == 100
    assert (final.downloaded_bytes, final.expected_bytes) == (100 * MB, 100 * MB)


def test_an_unknown_size_makes_the_bar_indeterminate() -> None:
    progress = DownloadProgress()
    progress.expect({"137": 90, "140": None})
    assert progress.update("137", downloaded=45, total=None).percent is None
    assert progress.update("140", downloaded=0, total=10).percent == 45


def test_a_restarted_or_growing_stream_does_not_move_the_bar_back() -> None:
    progress = DownloadProgress()
    assert progress.update("18", downloaded=50, total=100).percent == 50
    assert progress.update("18", downloaded=10, total=100).percent == 50
    assert progress.update("18", downloaded=60, total=400).percent == 50


def test_100_is_kept_for_a_finished_download() -> None:
    progress = DownloadProgress()
    assert progress.update("18", downloaded=120, total=100).percent == 99
    assert progress.update("18", downloaded=130, total=None, finished=True).percent == 100
