"""HTTP adapter for the optional Sim v2 API (section 9). Contains no queue policy."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import StrEnum
from typing import Any, Final
from urllib.parse import quote
from uuid import UUID

import httpx

SIM_BASE_URL: Final = "https://www.sim.ai"
SIM_TIMEOUT_S: Final = 30.0
MAX_RETRY_AFTER_S: Final = 24 * 60 * 60.0
_REJECTION_MESSAGES: Final[dict[int, str]] = {
    400: "Sim rejected the request payload (HTTP 400). Check your input map and workflow fields.",
    401: "Sim rejected the API key (HTTP 401). Check your Sim API key.",
    402: "Sim rejected the request because of billing or quota (HTTP 402).",
    403: "Sim denied access to this workflow (HTTP 403). Check your API key permissions.",
    404: "Sim could not find this workflow (HTTP 404). Check the workflow ID and deployment.",
    413: "Sim rejected the request because the payload is too large (HTTP 413).",
    415: "Sim rejected the request content type (HTTP 415).",
}
_UNSENDABLE_KEY_MSG: Final = (
    "The Sim API key has characters that cannot be sent. Save the Sim API key again."
)


class ExecuteOutcome(StrEnum):
    ACCEPTED = "accepted"
    CONFLICT = "conflict"
    AMBIGUOUS = "ambiguous"
    RETRYABLE = "retryable"
    NETWORK_ERROR = "network_error"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ExecuteResult:
    outcome: ExecuteOutcome
    http_status: int | None = None
    message: str | None = None
    retry_after_s: float | None = None


class PollOutcome(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    NOT_FOUND = "not_found"
    RETRYABLE = "retryable"
    NETWORK_ERROR = "network_error"
    REJECTED = "rejected"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class PollResult:
    outcome: PollOutcome
    http_status: int | None = None
    message: str | None = None
    retry_after_s: float | None = None


@dataclass(frozen=True)
class ConnectionResult:
    ok: bool
    http_status: int | None
    message: str


def sim_http_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """An httpx client pinned to Sim's HTTPS origin with redirects disabled."""
    return httpx.Client(
        base_url=SIM_BASE_URL,
        follow_redirects=False,
        timeout=SIM_TIMEOUT_S,
        headers={"User-Agent": "TubeVault"},
        transport=transport,
    )


class SimClient:
    """Stateless with respect to credentials: the key is passed per call and never stored."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client = client
        self._now = now

    def execute(
        self,
        workflow_id: str,
        run_id: str,
        payload: Mapping[str, Any],
        *,
        api_key: str,
    ) -> ExecuteResult:
        """Start an asynchronous workflow run with a fixed X-Run-Id."""
        safe_workflow = _checked_workflow_id(workflow_id)
        if not _sendable(api_key):
            return ExecuteResult(ExecuteOutcome.REJECTED, message=_UNSENDABLE_KEY_MSG)
        request = self._client.build_request(
            "POST",
            f"{SIM_BASE_URL}/api/v2/workflows/{safe_workflow}/execute",
            headers={
                "X-API-Key": api_key,
                "X-Run-Id": run_id,
                "Content-Type": "application/json",
            },
            json=payload,
        )
        try:
            response = self._client.send(request, follow_redirects=False)
        except httpx.TimeoutException:
            return ExecuteResult(
                ExecuteOutcome.NETWORK_ERROR, message="The request to Sim timed out."
            )
        except httpx.RequestError as exc:
            return ExecuteResult(
                ExecuteOutcome.NETWORK_ERROR,
                message=f"Could not reach Sim ({type(exc).__name__}).",
            )
        return self._classify_execute(response)

    def get_run(self, workflow_id: str, run_id: str, *, api_key: str) -> PollResult:
        """Read the current state of an existing workflow run."""
        safe_workflow = _checked_workflow_id(workflow_id)
        quoted_run = quote(run_id, safe="")
        if not _sendable(api_key):
            return PollResult(PollOutcome.REJECTED, message=_UNSENDABLE_KEY_MSG)
        request = self._client.build_request(
            "GET",
            f"{SIM_BASE_URL}/api/v2/workflows/{safe_workflow}/runs/{quoted_run}",
            headers={"X-API-Key": api_key},
        )
        try:
            response = self._client.send(request, follow_redirects=False)
        except httpx.TimeoutException:
            return PollResult(PollOutcome.NETWORK_ERROR, message="Polling Sim timed out.")
        except httpx.RequestError as exc:
            return PollResult(
                PollOutcome.NETWORK_ERROR,
                message=f"Could not reach Sim while checking the run ({type(exc).__name__}).",
            )
        return self._classify_poll(response)

    def test_connection(self, workflow_id: str, *, api_key: str) -> ConnectionResult:
        """Read-only check against the workflow runs list. Never executes the workflow."""
        safe_workflow = _checked_workflow_id(workflow_id)
        if not _sendable(api_key):
            return ConnectionResult(False, None, _UNSENDABLE_KEY_MSG)
        request = self._client.build_request(
            "GET",
            f"{SIM_BASE_URL}/api/v2/workflows/{safe_workflow}/runs",
            params={"limit": 1},
            headers={"X-API-Key": api_key},
        )
        try:
            response = self._client.send(request, follow_redirects=False)
        except httpx.TimeoutException:
            return ConnectionResult(False, None, "Connecting to Sim timed out.")
        except httpx.RequestError as exc:
            return ConnectionResult(
                False, None, f"Could not reach Sim ({type(exc).__name__})."
            )
        status = response.status_code
        if status == 200:
            return ConnectionResult(True, status, "Connected to Sim. Workflow runs are readable.")
        return ConnectionResult(False, status, _http_message(status))

    def _classify_execute(self, response: httpx.Response) -> ExecuteResult:
        status = response.status_code
        if status == 202:
            return ExecuteResult(ExecuteOutcome.ACCEPTED, http_status=status)
        if status == 409 and _error_code_matches(response, "RUN_ID_CONFLICT"):
            return ExecuteResult(
                ExecuteOutcome.CONFLICT,
                http_status=status,
                message="Sim reported that this run ID was already claimed.",
            )
        if status == 503 and _error_code_matches(response, "ASYNC_ENQUEUE_AMBIGUOUS"):
            return ExecuteResult(
                ExecuteOutcome.AMBIGUOUS,
                http_status=status,
                message="Sim could not confirm whether this run was queued.",
            )
        if status == 429 or 500 <= status <= 599:
            return ExecuteResult(
                ExecuteOutcome.RETRYABLE,
                http_status=status,
                message=_http_message(status),
                retry_after_s=_retry_after(response, self._now()),
            )
        return ExecuteResult(
            ExecuteOutcome.REJECTED,
            http_status=status,
            message=_http_message(status),
        )

    def _classify_poll(self, response: httpx.Response) -> PollResult:
        status = response.status_code
        if status == 200:
            return _parse_run_status(response)
        if status == 404:
            return PollResult(
                PollOutcome.NOT_FOUND,
                http_status=status,
                message="Sim could not find this run.",
            )
        if status == 429 or 500 <= status <= 599:
            return PollResult(
                PollOutcome.RETRYABLE,
                http_status=status,
                message=_http_message(status),
                retry_after_s=_retry_after(response, self._now()),
            )
        return PollResult(
            PollOutcome.REJECTED,
            http_status=status,
            message=_http_message(status),
        )

    def __repr__(self) -> str:
        return f"SimClient(base_url={SIM_BASE_URL!r})"


def _checked_workflow_id(workflow_id: str) -> str:
    parsed = UUID(workflow_id)
    if parsed.version != 4 or str(parsed) != workflow_id:
        raise ValueError("workflow_id must be a lowercase UUID4")
    return workflow_id


def _sendable(api_key: str) -> bool:
    """A header value is printable ASCII. httpx raises UnicodeEncodeError for anything else."""
    return api_key.isascii() and api_key.isprintable()


def _json_dict(response: httpx.Response) -> dict[str, Any] | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _error_code_matches(response: httpx.Response, expected: str) -> bool:
    body = _json_dict(response)
    if body is None:
        return expected in response.text
    candidates: list[object] = [body.get("code")]
    error = body.get("error")
    if isinstance(error, dict):
        candidates.append(error.get("code"))
        details = error.get("details")
        if isinstance(details, dict):
            candidates.append(details.get("code"))
    return any(isinstance(value, str) and value == expected for value in candidates)


def _extract_error(payload: Mapping[str, Any]) -> str | None:
    error = payload.get("error")
    if isinstance(error, str) and error.strip():
        return error.strip()
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    message = payload.get("message")
    if isinstance(message, str) and message.strip():
        return message.strip()
    return None


def _parse_run_status(response: httpx.Response) -> PollResult:
    body = _json_dict(response)
    if body is None:
        return PollResult(
            PollOutcome.UNRESOLVED, http_status=200, message="Sim returned unreadable run status."
        )
    inner = body.get("data")
    record: Mapping[str, Any] = inner if isinstance(inner, dict) else body
    state = record.get("status")
    if not isinstance(state, str):
        return PollResult(
            PollOutcome.UNRESOLVED, http_status=200, message="Sim response omitted the run status."
        )
    normalized = state.lower()
    if normalized == "completed":
        return PollResult(PollOutcome.COMPLETED, http_status=200)
    if normalized == "failed":
        detail = _extract_error(record) or "Sim reported that the workflow run failed."
        return PollResult(PollOutcome.FAILED, http_status=200, message=detail)
    if normalized == "cancelled":
        return PollResult(
            PollOutcome.FAILED, http_status=200, message="The workflow run was cancelled in Sim."
        )
    if normalized == "paused":
        return PollResult(PollOutcome.PAUSED, http_status=200, message="Waiting in Sim")
    if normalized in ("pending", "queued", "running", "redacting"):
        return PollResult(PollOutcome.RUNNING, http_status=200)
    return PollResult(
        PollOutcome.UNRESOLVED,
        http_status=200,
        message=f"Sim returned an unrecognized run status: {state}",
    )


def _retry_after(response: httpx.Response, now: datetime) -> float | None:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    text = raw.strip()
    try:
        return min(max(0.0, float(text)), MAX_RETRY_AFTER_S)
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    return min(max(0.0, (target - now).total_seconds()), MAX_RETRY_AFTER_S)


def _http_message(status: int) -> str:
    if status in _REJECTION_MESSAGES:
        return _REJECTION_MESSAGES[status]
    if 300 <= status <= 399:
        return f"Sim redirected the request (HTTP {status}), which TubeVault does not follow."
    if status == 429:
        return "Sim rate-limited the request (HTTP 429). Retrying later."
    if 500 <= status <= 599:
        return f"Sim returned a server error (HTTP {status})."
    return f"Sim returned an unexpected response (HTTP {status})."
