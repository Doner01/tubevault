"""Delivers completed archive notifications to Sim asynchronously (section 9)."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Final

from tubevault.domain.models import OutboxEntry, OutboxState
from tubevault.domain.sim import (
    MAX_EXECUTE_ATTEMPTS,
    MISSING_KEY_DELAY_S,
    NETWORK_RETRY_DELAY_S,
    POLL_INITIAL_DELAY_S,
    POLL_MAX_AGE_S,
    execute_retry_delay_s,
    next_poll_time,
)
from tubevault.infra.db import DatabaseError
from tubevault.infra.redact import Redactor
from tubevault.infra.repositories import OutboxRepository
from tubevault.infra.secrets import SecretStore, redact_secrets
from tubevault.infra.sim import (
    ExecuteOutcome,
    ExecuteResult,
    PollOutcome,
    PollResult,
    SimClient,
)

from .events import EventBus, OutboxChanged
from .live_settings import LiveSettings
from .runtime import Runtime

_log = logging.getLogger(__name__)
_MISSING_KEY_MSG: Final = "Sim API key is not set. Set SIM_API_KEY or save it in Settings."
_CHECK_SIM_MSG: Final = "Check Sim before sending again."
_TIMEOUT_TWICE_MSG: Final = (
    "Sim did not respond after retrying with the same run ID. Check Sim before sending again."
)
_POLL_EXPIRED_MSG: Final = (
    "Sim did not report a final status within 1 hour. Check Sim before sending again."
)


class OutboxWorker:
    """Sends pending rows and polls accepted ones. Never affects download state."""

    def __init__(
        self,
        *,
        outbox: OutboxRepository,
        settings: LiveSettings,
        secrets: SecretStore,
        redact: Redactor,
        client: SimClient,
        runtime: Runtime,
        events: EventBus,
    ) -> None:
        self._outbox = outbox
        self._settings = settings
        self._secrets = secrets
        self._redact = redact
        self._client = client
        self._runtime = runtime
        self._events = events
        self._run_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._poll_started_at: dict[str, datetime] = {}
        self._poll_delay_s: dict[str, float] = {}
        self._network_retried: set[str] = set()
        self._closing = False

    def has_due(self) -> bool:
        if self._closing or not self._settings().sim.enabled:
            return False
        return bool(self._outbox.due(self._runtime.now()))

    def close(self) -> None:
        self._closing = True

    def reset_entry(self, entry_id: str) -> None:
        with self._state_lock:
            self._poll_started_at.pop(entry_id, None)
            self._poll_delay_s.pop(entry_id, None)
            self._network_retried.discard(entry_id)

    def run_once(self) -> int:
        """Process every entry currently due. Returns how many were handled."""
        if not self._run_lock.acquire(blocking=False):
            return 0
        count = 0
        try:
            sim = self._settings().sim
            if self._closing or not sim.enabled:
                return 0
            for entry in self._outbox.due(self._runtime.now()):
                if self._closing or not self._settings().sim.enabled:
                    break
                workflow_id = self._settings().sim.workflow_id
                if entry.state is OutboxState.PENDING:
                    self._send(entry, workflow_id)
                    count += 1
                elif entry.state is OutboxState.ACCEPTED:
                    self._poll(entry, workflow_id)
                    count += 1
        except DatabaseError:
            _log.exception("the database failed while processing the Sim outbox")
        except Exception:  # noqa: BLE001 - Sim must never affect downloads or crash the scheduler
            _log.exception("Sim outbox processing failed")
        finally:
            self._run_lock.release()
        return count

    def _safe(self, message: str | None) -> str | None:
        return self._redact(message) if message else message

    def _save(
        self,
        entry_id: str,
        state: OutboxState,
        *,
        attempts: int | None = None,
        next_attempt_at: datetime | None = None,
        http_status: int | None = None,
        last_error: str | None = None,
    ) -> OutboxEntry:
        error = self._safe(last_error)
        if attempts is None:
            self._outbox.update(
                entry_id,
                state,
                next_attempt_at=next_attempt_at,
                http_status=http_status,
                last_error=error,
            )
        else:
            self._outbox.update(
                entry_id,
                state,
                attempts=attempts,
                next_attempt_at=next_attempt_at,
                http_status=http_status,
                last_error=error,
            )
        updated = self._outbox.get(entry_id)
        self._events.publish(OutboxChanged(updated))
        return updated

    def _send(self, entry: OutboxEntry, workflow_id: str) -> None:
        now = self._runtime.now()
        key = redact_secrets(self._secrets, self._redact.add)
        if key is None:
            self._save(
                entry.id,
                OutboxState.PENDING,
                next_attempt_at=now + timedelta(seconds=MISSING_KEY_DELAY_S),
                last_error=_MISSING_KEY_MSG,
            )
            return
        attempt = entry.attempts + 1
        sending = self._save(
            entry.id,
            OutboxState.SENDING,
            attempts=attempt,
            next_attempt_at=None,
            http_status=entry.http_status,
            last_error=None,
        )
        unexpected: str | None = None
        try:
            result = self._client.execute(workflow_id, sending.run_id, sending.payload, api_key=key)
        except Exception as exc:  # noqa: BLE001 - nobody knows whether the request left
            # Left as "sending", the entry would be stuck until the next start, and the
            # entries after it would not be sent in this pass. Treat it like a lost connection.
            _log.exception("sending outbox entry %s to Sim failed unexpectedly", entry.id)
            unexpected = f"Sending to Sim failed unexpectedly ({type(exc).__name__})."
            result = ExecuteResult(ExecuteOutcome.NETWORK_ERROR, message=unexpected)
        now = self._runtime.now()
        if result.outcome is ExecuteOutcome.ACCEPTED:
            with self._state_lock:
                self._network_retried.discard(entry.id)
                self._poll_started_at[entry.id] = now
                self._poll_delay_s[entry.id] = float(POLL_INITIAL_DELAY_S)
            self._save(
                entry.id,
                OutboxState.ACCEPTED,
                next_attempt_at=now + timedelta(seconds=POLL_INITIAL_DELAY_S),
                http_status=result.http_status,
                last_error=None,
            )
        elif result.outcome in (ExecuteOutcome.CONFLICT, ExecuteOutcome.AMBIGUOUS):
            self._reconcile(
                sending,
                workflow_id,
                key,
                http_status=result.http_status,
                reason=result.message or "Sim could not confirm this run.",
            )
        elif result.outcome is ExecuteOutcome.RETRYABLE:
            if attempt >= MAX_EXECUTE_ATTEMPTS:
                self.reset_entry(entry.id)
                self._save(
                    entry.id,
                    OutboxState.FAILED,
                    http_status=result.http_status,
                    last_error=result.message,
                )
            else:
                delay = execute_retry_delay_s(attempt, result.retry_after_s)
                self._save(
                    entry.id,
                    OutboxState.PENDING,
                    next_attempt_at=now + timedelta(seconds=delay),
                    http_status=result.http_status,
                    last_error=result.message,
                )
        elif result.outcome is ExecuteOutcome.NETWORK_ERROR:
            with self._state_lock:
                already_retried = entry.id in self._network_retried or (
                    entry.attempts >= 1 and entry.http_status is None
                )
                if not already_retried:
                    self._network_retried.add(entry.id)
            if already_retried:
                self.reset_entry(entry.id)
                twice = f"{unexpected} {_CHECK_SIM_MSG}" if unexpected else _TIMEOUT_TWICE_MSG
                self._save(entry.id, OutboxState.UNCERTAIN, last_error=twice)
            else:
                self._save(
                    entry.id,
                    OutboxState.PENDING,
                    next_attempt_at=now + timedelta(seconds=NETWORK_RETRY_DELAY_S),
                    http_status=None,
                    last_error=result.message,
                )
        else:
            self.reset_entry(entry.id)
            self._save(
                entry.id,
                OutboxState.FAILED,
                http_status=result.http_status,
                last_error=result.message,
            )

    def _reconcile(
        self,
        entry: OutboxEntry,
        workflow_id: str,
        api_key: str,
        *,
        http_status: int | None,
        reason: str,
    ) -> None:
        poll = self._get_run(workflow_id, entry, api_key)
        now = self._runtime.now()
        if poll.outcome is PollOutcome.COMPLETED:
            self.reset_entry(entry.id)
            self._save(entry.id, OutboxState.COMPLETED, http_status=poll.http_status)
        elif poll.outcome is PollOutcome.FAILED:
            self.reset_entry(entry.id)
            self._save(
                entry.id, OutboxState.FAILED, http_status=poll.http_status, last_error=poll.message
            )
        elif poll.outcome in (PollOutcome.RUNNING, PollOutcome.PAUSED):
            with self._state_lock:
                self._network_retried.discard(entry.id)
                self._poll_started_at[entry.id] = now
                self._poll_delay_s[entry.id] = float(POLL_INITIAL_DELAY_S)
            self._save(
                entry.id,
                OutboxState.ACCEPTED,
                next_attempt_at=now + timedelta(seconds=POLL_INITIAL_DELAY_S),
                http_status=poll.http_status,
                last_error=poll.message if poll.outcome is PollOutcome.PAUSED else None,
            )
        else:
            self.reset_entry(entry.id)
            detail = f"{reason} {poll.message}".strip() if poll.message else reason
            self._save(entry.id, OutboxState.UNCERTAIN, http_status=http_status, last_error=detail)

    def _poll(self, entry: OutboxEntry, workflow_id: str) -> None:
        now = self._runtime.now()
        with self._state_lock:
            started = self._poll_started_at.setdefault(entry.id, entry.created_at)
        if (now - started).total_seconds() >= POLL_MAX_AGE_S:
            self.reset_entry(entry.id)
            self._save(entry.id, OutboxState.UNCERTAIN, last_error=_POLL_EXPIRED_MSG)
            return
        key = redact_secrets(self._secrets, self._redact.add)
        if key is None:
            self._save(
                entry.id,
                OutboxState.ACCEPTED,
                next_attempt_at=now + timedelta(seconds=MISSING_KEY_DELAY_S),
                http_status=entry.http_status,
                last_error=_MISSING_KEY_MSG,
            )
            return
        poll = self._get_run(workflow_id, entry, key)
        self._apply_poll(entry, poll, started)

    def _get_run(self, workflow_id: str, entry: OutboxEntry, api_key: str) -> PollResult:
        try:
            return self._client.get_run(workflow_id, entry.run_id, api_key=api_key)
        except Exception as exc:  # noqa: BLE001 - the run's state is simply not known yet
            # Without an answer the entry would keep its state and its time, and be asked
            # about again on every tick. Treat it like a lost connection.
            _log.exception("checking outbox entry %s in Sim failed unexpectedly", entry.id)
            return PollResult(
                PollOutcome.NETWORK_ERROR,
                message=f"Checking the run in Sim failed unexpectedly ({type(exc).__name__}).",
            )

    def _apply_poll(self, entry: OutboxEntry, poll: PollResult, started: datetime) -> None:
        now = self._runtime.now()
        if poll.outcome is PollOutcome.COMPLETED:
            self.reset_entry(entry.id)
            self._save(entry.id, OutboxState.COMPLETED, http_status=poll.http_status)
            return
        if poll.outcome is PollOutcome.FAILED:
            self.reset_entry(entry.id)
            self._save(
                entry.id, OutboxState.FAILED, http_status=poll.http_status, last_error=poll.message
            )
            return
        if poll.outcome in (PollOutcome.NOT_FOUND, PollOutcome.REJECTED):
            self.reset_entry(entry.id)
            self._save(
                entry.id,
                OutboxState.UNCERTAIN,
                http_status=poll.http_status,
                last_error=poll.message,
            )
            return
        with self._state_lock:
            previous = self._poll_delay_s.get(entry.id)
        schedule = next_poll_time(now, started, previous, poll.retry_after_s)
        if schedule is None:
            self.reset_entry(entry.id)
            self._save(
                entry.id,
                OutboxState.UNCERTAIN,
                http_status=poll.http_status,
                last_error=_POLL_EXPIRED_MSG,
            )
            return
        next_at, delay = schedule
        with self._state_lock:
            self._poll_delay_s[entry.id] = delay
        self._save(
            entry.id,
            OutboxState.ACCEPTED,
            next_attempt_at=next_at,
            http_status=poll.http_status,
            last_error=None if poll.outcome is PollOutcome.RUNNING else poll.message,
        )
