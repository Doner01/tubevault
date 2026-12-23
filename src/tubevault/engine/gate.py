"""Reasons to start nothing new, shared by the whole queue (section 8)."""

from __future__ import annotations

from datetime import datetime, timedelta

from tubevault.domain.errors import POLICIES, ErrorCode

from .events import QueueState, QueueStatus


class QueueGate:
    """Not locked by itself. The scheduler only touches it while holding its own lock."""

    def __init__(self) -> None:
        self._stopped: ErrorCode | None = None
        self._blocked: ErrorCode | None = None
        self._blocked_after = 0
        self._waiting: ErrorCode | None = None
        self._until: datetime | None = None
        self._levels = {ErrorCode.RATE_LIMITED: 0, ErrorCode.NETWORK: 0}
        self.held: ErrorCode | None = None

    @property
    def status(self) -> QueueStatus:
        for state, code in (
            (QueueState.STOPPED, self._stopped),
            (QueueState.BLOCKED, self._blocked),
            (QueueState.WAITING, self._waiting),
            (QueueState.HELD, self.held),
        ):
            if code is not None:
                until = self._until if state is QueueState.WAITING else None
                return QueueStatus(state, code, POLICIES[code].message, until)
        return QueueStatus()

    @property
    def is_open(self) -> bool:
        """Whether YouTube may be contacted. A held queue may still read video details."""
        return self._stopped is None and self._blocked is None and self._waiting is None

    @property
    def is_blocked(self) -> bool:
        return self._blocked is not None

    @property
    def is_stopped(self) -> bool:
        return self._stopped is not None

    def level(self, code: ErrorCode) -> int:
        """How many shared waits for this problem have been used since the last success."""
        return self._levels[code]

    def waiting_for(self, code: ErrorCode) -> datetime | None:
        """When the shared wait for this problem ends, if there is one."""
        return self._until if self._waiting is code else None

    def next_wait(self, code: ErrorCode, now: datetime) -> datetime | None:
        """Start the next, longer wait. Returns None once every wait has been used.

        If the queue is already waiting for this problem, that wait counts for everyone.
        """
        running = self.waiting_for(code)
        if running is not None:
            return running
        delays = POLICIES[code].retry_delays_s
        level = self._levels[code]
        if level >= len(delays):
            return None
        self._levels[code] = level + 1
        self._waiting, self._until = code, now + timedelta(seconds=delays[level])
        return self._until

    def restore(self, code: ErrorCode, until: datetime, level: int) -> None:
        """Carry on with a wait that was running when the app closed."""
        self._waiting, self._until = code, until
        self._levels[code] = level

    def end_wait(self, now: datetime) -> None:
        if self._until is not None and now >= self._until:
            self._waiting = self._until = None

    def block(self, code: ErrorCode, last_action: int) -> None:
        """Wait for the user. last_action is the newest thing the user did up to now."""
        self._waiting = self._until = None
        self._blocked, self._blocked_after = code, last_action
        self._levels = dict.fromkeys(self._levels, 0)

    def unblock_after(self, last_action: int) -> None:
        if last_action > self._blocked_after:
            self._blocked = None

    def stop(self, code: ErrorCode) -> None:
        self._stopped = code

    def reached_youtube(self) -> None:
        """Something worked, so the next problem starts again with the shortest wait."""
        self._levels = dict.fromkeys(self._levels, 0)
