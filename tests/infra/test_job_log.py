from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from tubevault.engine.startup import open_service
from tubevault.infra.app_log import start_app_log
from tubevault.infra.job_log import JobLog, LogFollower
from tubevault.infra.paths import AppPaths
from tubevault.infra.redact import Redactor

UNIX = Redactor(["sk-secret", ""], home=Path("/home/ann"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("key=sk-secret!", "key=[redacted]!"),
        ("X-API-Key: abc123", "X-API-Key: [redacted]"),
        ('{"x-api-key": "abc123", "a": 1}', '{"x-api-key": "[redacted]", "a": 1}'),
        ("home:/home/ann/Videos", "home:~/Videos"),
        ("/home/ann", "~"),
        ("/home/anna/x /backup/home/ann-old", "/home/anna/x /backup/home/ann-old"),
        ("nothing to hide", "nothing to hide"),
    ],
)
def test_redaction(text: str, expected: str) -> None:
    assert UNIX(text) == expected


def test_a_key_header_is_hidden_in_its_bytes_form() -> None:
    """HTTP libraries keep headers as bytes, and that form can end up in a traceback."""
    assert UNIX("[(b'X-API-Key', b'abc123')]") == "[(b'X-API-Key', b'[redacted]')]"
    assert UNIX("x-api-key: bob") == "x-api-key: [redacted]"


class WindowsPath:
    """Lets the Windows form be tested on every platform."""

    def __str__(self) -> str:
        return r"C:\Users\Ann"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (r"-P home:C:\Users\Ann\Videos", r"-P home:~\Videos"),
        (r'"c:\\users\\ann\\x.mkv"', r'"~\\x.mkv"'),
        ("C:/Users/Ann/x", "~/x"),
        (r"C:\Users\Anna", r"C:\Users\Anna"),
    ],
)
def test_windows_home_folders_are_hidden(text: str, expected: str) -> None:
    redact = Redactor(home=WindowsPath())  # type: ignore[arg-type]
    assert redact(text) == expected


def test_a_log_is_rotated_and_redacted(tmp_path: Path) -> None:
    path = tmp_path / "logs" / "job.log"
    with JobLog(path, UNIX, max_bytes=30) as log:
        log.command(["yt-dlp", "-P", "home:/home/ann/My Videos"])
        log.write("после")
    assert path.with_name("job.log.1").read_text(encoding="utf-8") == (
        "$ yt-dlp -P 'home:~/My Videos'\n"
    )
    assert path.read_text(encoding="utf-8") == "после\n"
    with JobLog(path, UNIX) as log:
        log.write("again")
    assert path.read_text(encoding="utf-8") == "после\nagain\n"


def test_a_log_that_cannot_be_rotated_keeps_growing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses to rename a file while `tubevault log --follow` is reading it."""

    def refuse(*_: object) -> None:
        raise PermissionError("used by another process")

    path = tmp_path / "job.log"
    with JobLog(path, UNIX, max_bytes=1) as log:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", refuse)
            log.write("one")
        assert path.read_bytes() == b"one\n"
        log.write("two")
    assert path.with_name("job.log.1").read_bytes() == b"one\ntwo\n"


def test_a_log_is_followed_across_a_rotation(tmp_path: Path) -> None:
    path = tmp_path / "job.log"
    follower = LogFollower(path)
    assert follower.read() == []
    with JobLog(path, UNIX, max_bytes=20) as log:
        log.write("one")
        assert follower.read() == ["one"]
        log.write("two")
        log.write("three, which fills it")
        log.write("four")
        assert follower.read() == ["two", "three, which fills it", "four"]
        assert follower.read() == []
        assert LogFollower(path).read() == ["one", "two", "three, which fills it", "four"]
    with path.open("ab") as handle:
        handle.write("полов".encode()[:-1])
        handle.flush()
        assert follower.read() == []
        handle.write("полов".encode()[-1:] + b"\n")
    assert follower.read() == ["полов"]


@pytest.fixture
def _app_logger() -> Iterator[None]:
    """Undo what start_app_log changes for the whole process."""
    logger = logging.getLogger("tubevault")
    before = logger.level, logger.propagate, list(logger.handlers)
    yield
    for handler in set(logger.handlers) - set(before[2]):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(before[0])
    logger.propagate = before[1]


@pytest.mark.usefixtures("_app_logger")
def test_the_app_log_hides_secrets_even_in_tracebacks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "logs"
    start_app_log(folder, UNIX)
    try:
        raise RuntimeError("X-API-Key: abc123 in /home/ann/x")
    except RuntimeError:
        logging.getLogger("tubevault.engine").exception("failed with %s", "sk-secret")
    text = (folder / "tubevault.log").read_text(encoding="utf-8")
    assert "failed with [redacted]" in text
    assert "X-API-Key: [redacted] in ~/x" in text
    assert "Traceback" in text
    assert not any(secret in text for secret in ("sk-secret", "abc123", "/home/ann"))
    assert capsys.readouterr() == ("", "")


@pytest.mark.usefixtures("_app_logger")
def test_a_big_app_log_is_put_aside_at_the_next_start(tmp_path: Path) -> None:
    (tmp_path / "tubevault.log").write_text("old " * 10)
    start_app_log(tmp_path, UNIX, max_bytes=20)
    logging.getLogger("tubevault").info("new")
    assert (tmp_path / "tubevault.log.1").read_text() == "old " * 10
    assert "new" in (tmp_path / "tubevault.log").read_text()


@pytest.mark.usefixtures("_app_logger")
def test_the_service_opens_in_the_users_own_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths(*(tmp_path / name for name in ("config", "data", "cache", "logs")))
    monkeypatch.setattr(AppPaths, "for_user", lambda: paths)
    monkeypatch.setenv("SIM_API_KEY", "sk-from-environment")
    service = open_service()
    try:
        assert service.paths == paths
        logging.getLogger("tubevault").warning("sk-from-environment")
    finally:
        service.close()
    assert "[redacted]" in (paths.log_dir / "tubevault.log").read_text()
