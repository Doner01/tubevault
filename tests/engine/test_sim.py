"""T31 to T35: Sim outbox, protocol compliance, redaction, and isolation."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from fakes.tools import metadata
from fakes.world import A, B, World
from tubevault.domain.models import JobState, OutboxEntry, OutboxState
from tubevault.domain.settings import DEFAULT_SIM_WORKFLOW_ID
from tubevault.engine.archiver import Archiver
from tubevault.engine.events import OutboxChanged
from tubevault.engine.results import Refused
from tubevault.infra.app_log import start_app_log
from tubevault.infra.redact import Redactor
from tubevault.infra.repositories import OutboxRepository

KEY = "sk-sim-secret-token-999"
WF = DEFAULT_SIM_WORKFLOW_ID


class ScriptedSim:
    def __init__(self, steps: list[Any]) -> None:
        self.steps = list(steps)
        self.requests: list[tuple[httpx.Request, dict[str, Any] | None]] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        self.requests.append((request, body))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        assert isinstance(step, httpx.Response)
        return step


def _sim_world(
    tmp_path: Path,
    steps: list[Any],
    *,
    env_key: str | None = KEY,
    keychain_key: str | None = None,
    enabled: bool = True,
    input_map: dict[str, str | None] | None = None,
    redactor: Redactor | None = None,
) -> tuple[World, ScriptedSim]:
    sim = ScriptedSim(steps)
    env = {"SIM_API_KEY": env_key} if env_key is not None else {}
    world = World(tmp_path, sim_transport=sim.transport, sim_env=env, redactor=redactor)
    if keychain_key is not None:
        world.secrets.set_sim_key(keychain_key)
    world.configure(
        sim={
            "enabled": enabled,
            "workflow_id": WF,
            "input_map": input_map or {},
        }
    )
    assert world.service.acquire()
    return world, sim


def _archive_one(world: World) -> None:
    world.tools.videos[A] = metadata(
        A,
        description="d" * 4500,
        license="Creative Commons Attribution license (reuse allowed)",
    )
    job = world.add_ready(A)
    world.tick()
    assert world.state(job) is JobState.COMPLETED


# T31


def test_t31_request_format_and_no_local_paths(tmp_path: Path) -> None:
    world, sim = _sim_world(tmp_path, [httpx.Response(202, json={"runId": "ok"})])
    try:
        _archive_one(world)
        world.tick()
        assert len(sim.requests) == 1
        req, body = sim.requests[0]
        item = world.items()[0]
        assert req.method == "POST"
        assert str(req.url) == f"https://www.sim.ai/api/v2/workflows/{WF}/execute"
        assert req.headers["X-API-Key"] == KEY
        assert req.headers["X-Run-Id"] == f"tubevault-{item.id}"
        assert req.headers["Content-Type"].startswith("application/json")
        assert body is not None
        assert body["async"] is True
        payload = body["input"]
        assert payload["event"] == "archive.completed"
        assert payload["video_id"] == A
        assert payload["url"] == f"https://www.youtube.com/watch?v={A}"
        assert payload["title"] == item.title
        assert payload["channel"] == item.channel
        assert payload["duration_s"] == 100
        assert payload["rights_basis"] == "creative_commons"
        assert payload["license"] == "Creative Commons Attribution license (reuse allowed)"
        assert len(payload["description"]) == 4000
        assert payload["completed_at"] == "2026-12-22T11:40:00Z"
        text = json.dumps(body)
        assert str(world.library) not in text
        assert item.rel_path not in text
        assert item.sha256 not in text
        assert "rights_evidence" not in payload
        assert "rel_path" not in payload
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.ACCEPTED
        assert entry.run_id == f"tubevault-{item.id}"
        assert any(isinstance(ev, OutboxChanged) for ev in world.events)
    finally:
        world.close()


# T32


def test_t32_timeout_then_409_sends_same_run_id_twice(tmp_path: Path) -> None:
    world, sim = _sim_world(
        tmp_path,
        [
            httpx.ReadTimeout("timed out"),
            httpx.Response(409, json={"code": "RUN_ID_CONFLICT"}),
            httpx.Response(200, json={"data": {"status": "running"}}),
        ],
    )
    try:
        _archive_one(world)
        world.tick()
        [after_timeout] = world.service.list_outbox()
        assert after_timeout.state is OutboxState.PENDING
        assert after_timeout.attempts == 1
        assert len(sim.requests) == 1

        world.advance(10)
        world.tick()
        [after_conflict] = world.service.list_outbox()
        assert after_conflict.state is OutboxState.ACCEPTED
        assert after_conflict.attempts == 2
        assert len(sim.requests) == 3
        first_post, second_post, poll = [req for req, _ in sim.requests]
        assert first_post.method == "POST"
        assert second_post.method == "POST"
        assert first_post.headers["X-Run-Id"] == second_post.headers["X-Run-Id"]
        assert first_post.headers["X-Run-Id"] == after_conflict.run_id
        assert poll.method == "GET"
        assert poll.url.path.endswith(f"/runs/{after_conflict.run_id}")
    finally:
        world.close()


def test_t32_double_timeout_becomes_uncertain(tmp_path: Path) -> None:
    world, sim = _sim_world(
        tmp_path,
        [httpx.ReadTimeout("one"), httpx.ReadTimeout("two")],
    )
    try:
        _archive_one(world)
        world.tick()
        world.advance(10)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.UNCERTAIN
        assert entry.attempts == 2
        world.advance(3600)
        world.tick()
        assert len(sim.requests) == 2
    finally:
        world.close()


# T33


def test_t33_poll_backoff_and_one_hour_limit(tmp_path: Path) -> None:
    steps = [
        httpx.Response(202),
        httpx.Response(200, json={"status": "paused"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "completed"}),
    ]
    world, sim = _sim_world(tmp_path, steps)
    try:
        _archive_one(world)
        world.tick()
        for wait_s, expected_msg in (
            (10, "Waiting in Sim"),
            (20, None),
            (40, None),
            (80, None),
            (160, None),
            (300, None),
        ):
            before = len(sim.requests)
            world.advance(wait_s - 1)
            world.tick()
            assert len(sim.requests) == before
            world.advance(1)
            world.tick()
            [entry] = world.service.list_outbox()
            assert entry.state is OutboxState.ACCEPTED
            assert entry.last_error == expected_msg

        world.advance(300)
        world.tick()
        [done] = world.service.list_outbox()
        assert done.state is OutboxState.COMPLETED
        assert done.last_error is None
    finally:
        world.close()


def test_t33_poll_expires_after_one_hour(tmp_path: Path) -> None:
    world, _sim = _sim_world(
        tmp_path,
        [httpx.Response(202), httpx.Response(200, json={"status": "running"})],
    )
    try:
        _archive_one(world)
        world.tick()
        world.advance(3600)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.UNCERTAIN
        assert "1 hour" in (entry.last_error or "")
    finally:
        world.close()


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_t33_poll_terminal_failure_is_not_resent(tmp_path: Path, status: str) -> None:
    world, sim = _sim_world(
        tmp_path,
        [httpx.Response(202), httpx.Response(200, json={"status": status, "error": "bad input"})],
    )
    try:
        _archive_one(world)
        world.tick()
        world.advance(10)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.FAILED
        assert entry.attempts == 1
        world.advance(3600)
        world.tick()
        assert len(sim.requests) == 2
    finally:
        world.close()


@pytest.mark.parametrize(
    ("code", "body", "poll_resp", "expected"),
    [
        (409, {"code": "RUN_ID_CONFLICT"}, httpx.Response(404), OutboxState.UNCERTAIN),
        (
            503,
            {"error": {"details": {"code": "ASYNC_ENQUEUE_AMBIGUOUS"}}},
            httpx.Response(200, json={"status": "completed"}),
            OutboxState.COMPLETED,
        ),
        (
            503,
            {"error": {"details": {"code": "ASYNC_ENQUEUE_AMBIGUOUS"}}},
            httpx.Response(404),
            OutboxState.UNCERTAIN,
        ),
    ],
)
def test_t33_conflict_and_ambiguous_reconciliation(
    tmp_path: Path,
    code: int,
    body: dict[str, Any],
    poll_resp: httpx.Response,
    expected: OutboxState,
) -> None:
    world, sim = _sim_world(tmp_path, [httpx.Response(code, json=body), poll_resp])
    try:
        _archive_one(world)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is expected
        assert entry.attempts == 1
        assert [r.method for r, _ in sim.requests] == ["POST", "GET"]
    finally:
        world.close()


def test_t33_rate_limit_and_5xx_retry_up_to_five_attempts(tmp_path: Path) -> None:
    steps = [
        httpx.Response(429, headers={"Retry-After": "120"}),
        httpx.Response(500),
        httpx.Response(502),
        httpx.Response(503),
        httpx.Response(504),
    ]
    world, sim = _sim_world(tmp_path, steps)
    try:
        _archive_one(world)
        world.tick()
        [first] = world.service.list_outbox()
        assert (first.state, first.attempts, first.http_status) == (OutboxState.PENDING, 1, 429)
        world.advance(119)
        world.tick()
        assert len(sim.requests) == 1
        world.advance(1)
        world.tick()
        for delay_s in (30, 60, 120):
            world.advance(delay_s)
            world.tick()
        [final] = world.service.list_outbox()
        assert (final.state, final.attempts, final.http_status) == (OutboxState.FAILED, 5, 504)
        assert len({req.headers["X-Run-Id"] for req, _ in sim.requests}) == 1
    finally:
        world.close()


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413, 415])
def test_t33_client_errors_fail_immediately(tmp_path: Path, status: int) -> None:
    world, sim = _sim_world(tmp_path, [httpx.Response(status)])
    try:
        _archive_one(world)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.FAILED
        assert entry.attempts == 1
        assert entry.http_status == status
        assert entry.last_error
        if status == 401:
            assert "API key" in entry.last_error
        world.advance(3600)
        world.tick()
        assert len(sim.requests) == 1
    finally:
        world.close()


def test_t33_resend_uncertain_requires_confirmation_and_keeps_run_id(tmp_path: Path) -> None:
    world, sim = _sim_world(
        tmp_path,
        [
            httpx.Response(409, json={"code": "RUN_ID_CONFLICT"}),
            httpx.Response(404),
            httpx.Response(202),
        ],
    )
    try:
        _archive_one(world)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.UNCERTAIN
        with pytest.raises(Refused, match="twice"):
            world.service.resend_outbox(entry.id, confirmed=False)
        resent = world.service.resend_outbox(entry.id, confirmed=True)
        assert resent.state is OutboxState.PENDING
        assert resent.run_id == entry.run_id
        assert resent.attempts == 0
        world.tick()
        [accepted] = world.service.list_outbox()
        assert accepted.state is OutboxState.ACCEPTED
        assert accepted.run_id == entry.run_id
        assert sim.requests[0][0].headers["X-Run-Id"] == sim.requests[2][0].headers["X-Run-Id"]
        with pytest.raises(Refused, match="uncertain"):
            world.service.resend_outbox(entry.id, confirmed=True)
    finally:
        world.close()


def test_recovery_returns_sending_to_pending_with_same_run_id(tmp_path: Path) -> None:
    world, _sim = _sim_world(tmp_path, [httpx.Response(202)])
    try:
        _archive_one(world)
        [entry] = world.service.list_outbox()
        world.service._outbox.update(entry.id, OutboxState.SENDING, attempts=1)
        world.restart()
        [recovered] = world.service.list_outbox()
        assert recovered.state is OutboxState.PENDING
        assert recovered.run_id == entry.run_id
    finally:
        world.close()


def test_outbox_insert_is_atomic_with_archive_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, _sim = _sim_world(tmp_path, [])
    try:
        world.tools.videos[A] = metadata(A)
        job = world.add_ready(A)
        running = world.service._jobs.transition(
            job.id, JobState.RUNNING, code="STARTED", message="Started"
        )

        def fail(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("outbox insert boom")

        monkeypatch.setattr(OutboxRepository, "add", fail)
        with pytest.raises(RuntimeError, match="outbox insert boom"):
            Archiver.commit(
                world.service._archiver,
                running,
                world.library / "missing.mkv",
                _fake_checkpoint(),
            )
        assert world.items() == []
        assert world.job(job).state is JobState.RUNNING
        assert world.service.list_outbox() == []
    finally:
        world.close()


def _fake_checkpoint() -> Any:
    from tubevault.engine.checkpoint import Checkpoint, VerifiedFile

    verified = VerifiedFile(size_bytes=10, sha256="a" * 64, duration_s=100.0)
    return Checkpoint(file="x.mkv", verified=verified)


# T34


@pytest.fixture
def _app_logger() -> Iterator[None]:
    logger = logging.getLogger("tubevault")
    before = logger.level, logger.propagate, list(logger.handlers)
    yield
    for handler in set(logger.handlers) - set(before[2]):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(before[0])
    logger.propagate = before[1]


@pytest.mark.usefixtures("_app_logger")
def test_t34_sim_key_absent_from_logs_db_settings_repr_and_children(tmp_path: Path) -> None:
    keychain_secret = "sk-keychain-only-secret-777"
    redactor = Redactor()
    start_app_log(tmp_path / "logs", redactor)
    world, _sim = _sim_world(
        tmp_path,
        [
            httpx.Response(500, json={"error": f"echo {keychain_secret}"}),
            httpx.Response(200, json={"data": []}),
        ],
        env_key=None,
        keychain_key=keychain_secret,
        redactor=redactor,
    )
    try:
        _archive_one(world)
        world.tick()
        logging.getLogger("tubevault.sim").error(
            "leak test %s X-API-Key: %s", keychain_secret, keychain_secret
        )
        [entry] = world.service.list_outbox()
        assert isinstance(entry, OutboxEntry)
        assert keychain_secret not in repr(entry)
        assert keychain_secret not in repr(world.secrets)
        assert keychain_secret not in repr(world.service.settings)
        assert keychain_secret not in repr(world.service._sim_client)
        assert keychain_secret not in repr(redactor)
        assert keychain_secret not in world.paths.settings_file.read_text(encoding="utf-8")
        assert keychain_secret not in world.paths.database_file.read_bytes().decode("latin-1")
        assert keychain_secret not in world.service.test_sim_connection().message
        for log_file in world.paths.log_dir.rglob("*.log*"):
            assert keychain_secret not in log_file.read_text(encoding="utf-8", errors="replace")
        # FakeTools.start already asserts "SIM_API_KEY" not in env for every child process.
        assert world.tools.calls
    finally:
        world.close()


# T35


@pytest.mark.parametrize("enabled", [False, True])
def test_t35_sim_down_or_disabled_still_completes_job(tmp_path: Path, enabled: bool) -> None:
    steps = [httpx.ConnectError("down")] if enabled else []
    world, sim = _sim_world(tmp_path, steps, enabled=enabled)
    try:
        _archive_one(world)
        world.tick()
        assert len(world.items()) == 1
        assert world.jobs(JobState.COMPLETED)
        if not enabled:
            assert world.service.list_outbox() == []
            assert sim.requests == []
        else:
            [entry] = world.service.list_outbox()
            assert entry.state is OutboxState.PENDING
    finally:
        world.close()


def test_missing_api_key_holds_outbox_without_burning_attempts(tmp_path: Path) -> None:
    world, sim = _sim_world(tmp_path, [], env_key=None, keychain_key=None, enabled=True)
    try:
        _archive_one(world)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.PENDING
        assert entry.attempts == 0
        assert "not set" in (entry.last_error or "")
        assert sim.requests == []
    finally:
        world.close()


# Anything else that goes wrong while talking to Sim


def test_an_unexpected_error_while_sending_is_retried_once_with_the_same_run_id(
    tmp_path: Path,
) -> None:
    world, sim = _sim_world(tmp_path, [RuntimeError("a bug"), httpx.Response(202)])
    try:
        _archive_one(world)
        world.tick()
        [waiting] = world.service.list_outbox()
        assert waiting.state is OutboxState.PENDING, "left as sending, it is stuck until a restart"
        assert waiting.attempts == 1
        assert "RuntimeError" in (waiting.last_error or "")
        world.tick()
        assert len(sim.requests) == 1

        world.advance(10)
        world.tick()
        [accepted] = world.service.list_outbox()
        assert accepted.state is OutboxState.ACCEPTED
        first, again = [request for request, _ in sim.requests]
        assert first.headers["X-Run-Id"] == again.headers["X-Run-Id"] == accepted.run_id
    finally:
        world.close()


def test_an_unexpected_error_while_sending_twice_becomes_uncertain(tmp_path: Path) -> None:
    world, sim = _sim_world(tmp_path, [RuntimeError("a bug"), KeyError("another")])
    try:
        _archive_one(world)
        world.tick()
        world.advance(10)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.UNCERTAIN
        assert entry.attempts == 2
        assert "KeyError" in (entry.last_error or "")
        assert "Check Sim before sending again" in (entry.last_error or "")
        world.advance(3600)
        world.tick()
        assert len(sim.requests) == 2
    finally:
        world.close()


def test_an_unexpected_error_while_polling_waits_instead_of_asking_on_every_tick(
    tmp_path: Path,
) -> None:
    steps = [
        httpx.Response(202),
        RuntimeError("a bug"),
        httpx.Response(200, json={"status": "completed"}),
    ]
    world, sim = _sim_world(tmp_path, steps)
    try:
        _archive_one(world)
        world.tick()
        world.advance(10)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.ACCEPTED
        assert "RuntimeError" in (entry.last_error or "")
        assert entry.next_attempt_at == world.now + timedelta(seconds=20)
        world.advance(19)
        world.tick()
        assert len(sim.requests) == 2

        world.advance(1)
        world.tick()
        [done] = world.service.list_outbox()
        assert done.state is OutboxState.COMPLETED
    finally:
        world.close()


def test_an_unexpected_error_while_looking_for_a_claimed_run_becomes_uncertain(
    tmp_path: Path,
) -> None:
    steps = [httpx.Response(409, json={"code": "RUN_ID_CONFLICT"}), RuntimeError("a bug")]
    world, sim = _sim_world(tmp_path, steps)
    try:
        _archive_one(world)
        world.tick()
        [entry] = world.service.list_outbox()
        assert entry.state is OutboxState.UNCERTAIN, "left as sending, it is stuck until a restart"
        assert "RuntimeError" in (entry.last_error or "")
        assert [request.method for request, _ in sim.requests] == ["POST", "GET"]
    finally:
        world.close()


def test_one_entry_that_cannot_be_sent_does_not_hold_back_the_next(tmp_path: Path) -> None:
    world, sim = _sim_world(tmp_path, [RuntimeError("a bug"), httpx.Response(202)])
    try:
        world.configure(max_concurrent=2, job_gap_seconds=0)
        jobs = [world.add_ready(video) for video in (A, B)]
        world.tick()
        assert [world.state(job) for job in jobs] == [JobState.COMPLETED] * 2
        world.tick()
        assert sorted(entry.state for entry in world.service.list_outbox()) == [
            OutboxState.ACCEPTED,
            OutboxState.PENDING,
        ]
        assert len(sim.requests) == 2
    finally:
        world.close()
