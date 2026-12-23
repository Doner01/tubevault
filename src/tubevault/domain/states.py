"""The job state machine from section 5.1 of the spec."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from .models import JobState

_S = JobState

TRANSITIONS: Final[Mapping[JobState, frozenset[JobState]]] = {
    _S.PROBING: frozenset({_S.NEEDS_REVIEW, _S.QUEUED, _S.FAILED, _S.CANCELLED}),
    _S.NEEDS_REVIEW: frozenset({_S.QUEUED, _S.CANCELLED}),
    _S.QUEUED: frozenset({_S.RUNNING, _S.PAUSED, _S.CANCELLED}),
    _S.RUNNING: frozenset(
        {_S.COMPLETED, _S.PAUSED, _S.RETRY_WAIT, _S.FAILED, _S.CANCELLED, _S.QUEUED}
    ),
    _S.PAUSED: frozenset({_S.QUEUED, _S.CANCELLED}),
    _S.RETRY_WAIT: frozenset({_S.QUEUED, _S.PAUSED, _S.CANCELLED}),
    # failed -> probing is a documented deviation: see docs/GATE.md.
    _S.FAILED: frozenset({_S.QUEUED, _S.PROBING, _S.CANCELLED}),
    _S.COMPLETED: frozenset(),
    _S.CANCELLED: frozenset(),
}

RIGHTS_REQUIRED_STATES: Final = frozenset({_S.QUEUED, _S.RUNNING, _S.COMPLETED})
FINAL_STATES: Final = frozenset({_S.COMPLETED, _S.CANCELLED})
INACTIVE_STATES: Final = FINAL_STATES | {_S.FAILED}


class InvalidTransition(Exception):
    def __init__(self, current: JobState, target: JobState, reason: str) -> None:
        super().__init__(f"cannot move a job from {current} to {target}: {reason}")
        self.current = current
        self.target = target
        self.reason = reason


def transition(
    current: JobState,
    target: JobState,
    *,
    has_rights: bool,
    crash_recovery: bool = False,
) -> JobState:
    """Return the new state, or raise InvalidTransition.

    has_rights says whether the job will have a rights basis once the change is applied.
    """
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(current, target, "not an allowed step")
    if target in RIGHTS_REQUIRED_STATES and not has_rights:
        raise InvalidTransition(current, target, "the job has no rights basis")
    if current is _S.RUNNING and target is _S.QUEUED and not crash_recovery:
        raise InvalidTransition(current, target, "only crash recovery may do this")
    if current is _S.FAILED and target is _S.PROBING and has_rights:
        raise InvalidTransition(current, target, "rights are already known, so retry from queued")
    return target


def retry_target(*, has_rights: bool) -> JobState:
    """Where a failed job goes when the user retries it."""
    return _S.QUEUED if has_rights else _S.PROBING
