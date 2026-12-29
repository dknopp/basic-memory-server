"""The step model: check what is there, change it only when needed, then check again."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Mode(Enum):
    """What a run does: install changes, or only report (check, doctor)."""

    INSTALL = "install"
    CHECK = "check"
    DOCTOR = "doctor"

    @property
    def applies_changes(self) -> bool:
        """True only when installing."""
        return self is Mode.INSTALL

    @property
    def stops_on_failure(self) -> bool:
        """Install and check stop at a failure; doctor keeps going, since later diagnostics explain it."""
        return self is not Mode.DOCTOR


class State(Enum):
    """Outcome of a step's check."""

    OK = "ok"
    CHANGE = "change"  # install mode will change something
    WARN = "warn"  # works, but worth knowing
    FAIL = "fail"  # cannot continue
    SKIP = "skip"  # check mode: depends on changes not yet applied


@dataclass(frozen=True)
class Status:
    """A step's state and a one-line explanation."""

    state: State
    detail: str

    @classmethod
    def ok(cls, detail: str) -> Status:
        """Already in place."""
        return cls(State.OK, detail)

    @classmethod
    def change(cls, detail: str) -> Status:
        """Needs a change; `detail` says what apply() will do."""
        return cls(State.CHANGE, detail)

    @classmethod
    def warn(cls, detail: str) -> Status:
        """Works, with a caveat."""
        return cls(State.WARN, detail)

    @classmethod
    def fail(cls, detail: str) -> Status:
        """Cannot continue."""
        return cls(State.FAIL, detail)


class Step(Protocol):
    """One part of the setup.

    A step whose class sets `needs_running_server = True` is skipped in check mode once an earlier
    step has a pending change, because its result would describe the old setup.
    """

    name: str

    def check(self) -> Status:
        """Report the current state without changing anything; raise one of STEP_PROBLEMS if it can't be read."""

    def apply(self) -> None:
        """Make the change check() described; raise one of STEP_PROBLEMS if it fails."""


class StepError(Exception):
    """A step could not read its state or make its change; the message is shown to the user."""


# What a step may run into: its own errors, and files it can't read, write or decode.
# Anything else is a bug and shows as one.
STEP_PROBLEMS = (StepError, OSError, UnicodeDecodeError)


@dataclass(frozen=True)
class StepResult:
    """What happened to one step."""

    name: str
    status: Status
    changed: bool = False


Reporter = Callable[[StepResult], None]


def run_steps(steps: Sequence[Step], mode: Mode, report: Reporter) -> list[StepResult]:
    """Check each step and, when installing, apply and re-check those that need a change.

    Stops at the first step that fails, because later steps depend on earlier ones.
    """
    results: list[StepResult] = []
    pending = False
    for step in steps:
        if pending and getattr(step, "needs_running_server", False):
            result = StepResult(step.name, Status(State.SKIP, "checked once the changes above are applied"))
            results.append(result)
            report(result)
            continue
        result = _run_step(step, mode.applies_changes)
        pending = pending or result.status.state is State.CHANGE
        results.append(result)
        report(result)
        if result.status.state is State.FAIL and mode.stops_on_failure:
            break
    return results


def _run_step(step: Step, apply_changes: bool) -> StepResult:
    try:
        status = step.check()
        if status.state is not State.CHANGE or not apply_changes:
            return StepResult(step.name, status)
        step.apply()
        after = step.check()
    except STEP_PROBLEMS as error:
        return StepResult(step.name, Status.fail(str(error)))
    if after.state is State.CHANGE:
        return StepResult(step.name, Status.fail(f"still needs a change after applying it: {after.detail}"))
    return StepResult(step.name, after, changed=True)
