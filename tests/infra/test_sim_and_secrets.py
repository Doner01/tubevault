"""Tests for domain/sim.py, SecretStore, and SimClient."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from keyring.backends.chainer import ChainerBackend
from keyring.backends.fail import Keyring as FailKeyring
from keyring.errors import KeyringError

from fakes.world import NOW, FakeKeyring
from tubevault.domain.models import (
    ArchiveItem,
    Container,
    FormatKey,
    LoudnessPreset,
    RightsBasis,
)
from tubevault.domain.settings import DEFAULT_SIM_WORKFLOW_ID, Settings
from tubevault.domain.sim import (
    SIM_FIELDS,
    build_sim_payload,
    execute_retry_delay_s,
    mapped_sim_fields,
    next_poll_time,
    run_id_for,
)
from tubevault.infra.secrets import (
    KeychainUnavailable,
    SecretStatus,
    SecretStore,
    _is_secure_backend,
)
from tubevault.infra.sim import (
    MAX_RETRY_AFTER_S,
    SIM_BASE_URL,
    ExecuteOutcome,
    PollOutcome,
    SimClient,
    sim_http_client,
)

WF = DEFAULT_SIM_WORKFLOW_ID
KEY = "sk-sim-super-secret-value"


def _item(new_id: str, **overrides: Any) -> ArchiveItem:
    values: dict[str, Any] = {
        "id": new_id,
        "job_id": new_id,
        "video_id": "AAAAAAAAAAA",
        "canonical_url": "https://www.youtube.com/watch?v=AAAAAAAAAAA",
        "title": "Example lecture",
        "channel": "Example Channel",
        "duration_s": 1830.0,
        "format_key": FormatKey.V1080,
        "container": Container.MKV,
        "loudness_preset": LoudnessPreset.R128,
        "rel_path": "Example Channel/2026-01-15 - Example lecture [AAAAAAAAAAA].mkv",
        "size_bytes": 1000,
        "sha256": "a" * 64,
        "license_raw": "Creative Commons Attribution license (reuse allowed)",
        "rights_basis": RightsBasis.CREATIVE_COMMONS,
        "rights_evidence": "private evidence",
        "completed_at": NOW,
    }
    return ArchiveItem.model_validate(values | overrides)


# Domain helpers


def test_build_sim_payload_and_input_map() -> None:
    item = _item("00000000-0000-4000-8000-000000000001")
    desc = "x" * 5000
    payload = build_sim_payload(item, desc, {})
    assert payload["async"] is True
    data = payload["input"]
    assert tuple(data.keys()) == SIM_FIELDS
    assert data["event"] == "archive.completed"
    assert data["duration_s"] == 1830
    assert len(data["description"]) == 4000
    assert data["completed_at"] == "2026-12-22T11:40:00Z"
    for forbidden in ("rel_path", "final_path", "sha256", "size_bytes", "rights_evidence"):
        assert forbidden not in data
    assert "private evidence" not in json.dumps(payload)
    assert run_id_for(item.id) == f"tubevault-{item.id}"

    mapped = build_sim_payload(item, None, {"title": "name", "channel": None, "license": None})
    assert mapped["input"]["name"] == "Example lecture"
    assert mapped["input"]["description"] is None
    assert "channel" not in mapped["input"]
    assert "license" not in mapped["input"]
    assert ("title", "name") in mapped_sim_fields({"title": "name", "channel": None})
    assert ("channel", None) in mapped_sim_fields({"title": "name", "channel": None})

    with pytest.raises(ValueError, match="two fields"):
        build_sim_payload(item, None, {"title": "same", "channel": "same"})


def test_settings_reject_duplicate_input_map_targets(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="more than one field"):
        Settings.model_validate(
            {"library_dir": tmp_path, "sim": {"input_map": {"title": "x", "channel": "x"}}}
        )
    with pytest.raises(ValueError, match="more than one field"):
        Settings.model_validate({"library_dir": tmp_path, "sim": {"input_map": {"title": "url"}}})


def test_schedule_helpers() -> None:
    assert [execute_retry_delay_s(i, None) for i in range(1, 7)] == [10, 30, 60, 120, 300, 300]
    assert execute_retry_delay_s(1, 45.0) == 45.0
    assert execute_retry_delay_s(1, -5.0) == 0.0

    start = NOW
    first = next_poll_time(start, start, None)
    assert first == (start + timedelta(seconds=10), 10.0)
    second = next_poll_time(start + timedelta(seconds=10), start, 10.0)
    assert second == (start + timedelta(seconds=30), 20.0)
    capped = next_poll_time(start + timedelta(seconds=100), start, 200.0)
    assert capped == (start + timedelta(seconds=400), 300.0)
    honored = next_poll_time(start + timedelta(seconds=10), start, 10.0, retry_after_s=90.0)
    assert honored == (start + timedelta(seconds=100), 90.0)
    clamped = next_poll_time(start + timedelta(seconds=3580), start, 300.0)
    assert clamped == (start + timedelta(seconds=3600), 300.0)
    assert next_poll_time(start + timedelta(seconds=3600), start, 300.0) is None


# SecretStore


def test_secret_store_env_precedence_and_keychain() -> None:
    env: dict[str, str] = {}
    ring = FakeKeyring()
    store = SecretStore(env=env, backend=ring)
    assert store.status().source is SecretStatus.NOT_SET
    assert store.get_sim_key() is None
    assert KEY not in repr(store)

    with pytest.raises(ValueError, match="non-empty"):
        store.set_sim_key("   ")

    store.set_sim_key(f"  {KEY}  ")
    assert store.get_sim_key() == KEY
    assert store.status().source is SecretStatus.KEYCHAIN
    assert store.status().keychain_has_key is True
    assert KEY not in repr(store.status())
    assert KEY not in repr(store)

    env["SIM_API_KEY"] = "env-override"
    assert store.get_sim_key() == "env-override"
    assert store.status().source is SecretStatus.ENVIRONMENT
    assert store.status().keychain_has_key is True

    store.delete_sim_key()
    store.delete_sim_key()  # idempotent
    env.clear()
    assert store.get_sim_key() is None
    assert store.status().source is SecretStatus.NOT_SET


def test_secret_store_rejects_unavailable_or_insecure_backend() -> None:
    store = SecretStore(env={}, backend=None, use_system_keyring=False)
    info = store.status()
    assert info.keychain_available is False
    assert info.keychain_detail is not None
    with pytest.raises(KeychainUnavailable):
        store.set_sim_key(KEY)
    with pytest.raises(KeychainUnavailable):
        store.delete_sim_key()

    class BrokenBackend:
        def get_password(self, service: str, username: str) -> str | None:
            raise KeyringError("locked")

        def set_password(self, service: str, username: str, password: str) -> None:
            raise KeyringError("locked")

        def delete_password(self, service: str, username: str) -> None:
            raise KeyringError("locked")

    broken = SecretStore(env={}, backend=BrokenBackend())
    assert broken.get_sim_key() is None
    assert broken.status().keychain_available is False
    assert broken.status().source is SecretStatus.NOT_SET
    with pytest.raises(KeychainUnavailable):
        broken.set_sim_key(KEY)
    with pytest.raises(KeychainUnavailable):
        broken.delete_sim_key()

    class PlaintextKeyring:
        priority = 0.5

    class GoodKeyring:
        priority = 5.0

    class FakeChainer(ChainerBackend):
        def __init__(self, items: list[object]) -> None:
            self._items = items

        @property
        def backends(self) -> list[object]:
            return self._items

    fail_ring = FailKeyring()  # type: ignore[no-untyped-call]
    chainer_bad = FakeChainer([fail_ring])
    chainer_good = FakeChainer([fail_ring, GoodKeyring()])
    assert not _is_secure_backend(fail_ring)
    assert not _is_secure_backend(PlaintextKeyring())  # type: ignore[arg-type]
    assert not _is_secure_backend(chainer_bad)
    assert _is_secure_backend(GoodKeyring())  # type: ignore[arg-type]
    assert _is_secure_backend(chainer_good)


# SimClient


def _make_client(
    handler: Any,
) -> tuple[httpx.Client, SimClient]:
    http = sim_http_client(httpx.MockTransport(handler))
    return http, SimClient(http, now=lambda: NOW)


def test_sim_client_rejects_bad_workflow_id_and_redirects() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "https://evil.example/steal"})

    http, client = _make_client(handler)
    with http:
        assert KEY not in repr(client)
        with pytest.raises(ValueError, match="UUID"):
            client.execute("../../evil", "run-1", {"input": {}}, api_key=KEY)
        result = client.execute(WF, "run-1", {"input": {}}, api_key=KEY)
        assert result.outcome is ExecuteOutcome.REJECTED
        assert result.http_status == 302
        assert "does not follow" in (result.message or "")
        assert len(seen) == 1
        assert str(seen[0].url) == f"{SIM_BASE_URL}/api/v2/workflows/{WF}/execute"
        assert KEY not in (result.message or "")

        conn = client.test_connection(WF, api_key=KEY)
        assert not conn.ok
        assert conn.http_status == 302
        assert len(seen) == 2
        assert seen[1].method == "GET"


def test_sim_client_execute_responses() -> None:
    future_date = format_datetime(NOW + timedelta(seconds=120), usegmt=True)
    cases: list[tuple[httpx.Response, ExecuteOutcome, float | None]] = [
        (httpx.Response(202, json={"runId": "r"}), ExecuteOutcome.ACCEPTED, None),
        (httpx.Response(409, json={"code": "RUN_ID_CONFLICT"}), ExecuteOutcome.CONFLICT, None),
        (
            httpx.Response(503, json={"error": {"details": {"code": "ASYNC_ENQUEUE_AMBIGUOUS"}}}),
            ExecuteOutcome.AMBIGUOUS,
            None,
        ),
        (httpx.Response(429, headers={"Retry-After": "42"}), ExecuteOutcome.RETRYABLE, 42.0),
        (
            httpx.Response(500, headers={"Retry-After": future_date}),
            ExecuteOutcome.RETRYABLE,
            120.0,
        ),
        (httpx.Response(409, json={"code": "OTHER"}), ExecuteOutcome.REJECTED, None),
    ]
    queue = list(cases)
    http, client = _make_client(lambda _req: queue.pop(0)[0])
    with http:
        for _resp, outcome, retry_after in cases:
            result = client.execute(WF, "tubevault-1", {"input": {}, "async": True}, api_key=KEY)
            assert result.outcome is outcome
            assert result.retry_after_s == retry_after


def test_sim_client_poll_and_connection() -> None:
    responses = [
        httpx.Response(200, json={"data": {"status": "completed"}}),
        httpx.Response(200, json={"data": {"status": "failed", "error": {"message": "boom"}}}),
        httpx.Response(200, json={"status": "cancelled"}),
        httpx.Response(200, json={"status": "paused"}),
        httpx.Response(200, json={"status": "running"}),
        httpx.Response(200, json={"status": "mystery"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(404),
        httpx.Response(401),
        httpx.Response(503),
        httpx.Response(200, json={"data": []}),
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responses.pop(0)

    http, client = _make_client(handler)
    with http:
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.COMPLETED
        failed = client.get_run(WF, "tubevault-1", api_key=KEY)
        assert (failed.outcome, failed.message) == (PollOutcome.FAILED, "boom")
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.FAILED
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.PAUSED
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.RUNNING
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.UNRESOLVED
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.UNRESOLVED
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.NOT_FOUND
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.REJECTED
        assert client.get_run(WF, "tubevault-1", api_key=KEY).outcome is PollOutcome.RETRYABLE
        conn = client.test_connection(WF, api_key=KEY)
        assert conn.ok
        assert seen[-1].method == "GET"
        assert str(seen[-1].url) == f"{SIM_BASE_URL}/api/v2/workflows/{WF}/runs?limit=1"
        assert seen[-1].headers["X-API-Key"] == KEY


@pytest.mark.parametrize("key", ["sk-\u043a\u043b\u044e\u0447", "sk-one\r\nX-Other: two"])
def test_sim_client_refuses_a_key_that_cannot_be_a_header(key: str) -> None:
    """Such a key used to raise UnicodeEncodeError, which left the outbox entry in 'sending'."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "running"})

    http, client = _make_client(handler)
    with http:
        sent = client.execute(WF, "tubevault-1", {"input": {}}, api_key=key)
        polled = client.get_run(WF, "tubevault-1", api_key=key)
        conn = client.test_connection(WF, api_key=key)
    assert (sent.outcome, polled.outcome, conn.ok) == (
        ExecuteOutcome.REJECTED,
        PollOutcome.REJECTED,
        False,
    )
    for message in (sent.message, polled.message, conn.message):
        assert message is not None
        assert "API key" in message
        assert key not in message
    assert seen == []


@pytest.mark.parametrize(
    "header", ["inf", "1e400", "1e15", "99999999999", "Fri, 31 Dec 9999 23:59:59 GMT"]
)
def test_sim_client_keeps_retry_after_usable(header: str) -> None:
    """The engine adds the delay to a date. An endless one raised OverflowError there."""
    http, client = _make_client(lambda _req: httpx.Response(429, headers={"Retry-After": header}))
    with http:
        sent = client.execute(WF, "tubevault-1", {"input": {}}, api_key=KEY)
        polled = client.get_run(WF, "tubevault-1", api_key=KEY)
    for delay in (sent.retry_after_s, polled.retry_after_s):
        assert delay == MAX_RETRY_AFTER_S
        assert NOW + timedelta(seconds=execute_retry_delay_s(1, delay)) > NOW


def test_the_keychain_library_is_loaded_only_when_a_key_is_needed() -> None:
    code = (
        "import sys; import tubevault.cli.main; from tubevault.infra.secrets import SecretStore; "
        "store = SecretStore(env={'SIM_API_KEY': 'x'}); "
        "print(store.get_sim_key(), 'keyring' in sys.modules, 'win32ctypes' in sys.modules); "
        "from tubevault.infra import secrets; secrets._default_backend(); "
        "print('keyring' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["x", "False", "False", "True"]
