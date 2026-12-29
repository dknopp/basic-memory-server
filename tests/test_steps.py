"""run_steps per Mode: check, apply, re-check, stop on failure, skip in check mode."""

from __future__ import annotations

import pytest

from bm_server.steps import Mode, State, Status, StepError, StepResult, run_steps


class ScriptedStep:
    """A step whose check() returns the given statuses in turn, or raises the given exceptions."""

    def __init__(
        self, name: str, *statuses: Status | Exception, error: Exception | None = None, needs_server: bool = False
    ) -> None:
        self.name = name
        self.statuses = list(statuses)
        self.error = error
        self.applied = False
        self.needs_running_server = needs_server

    def check(self) -> Status:
        """Next scripted status; the last one repeats."""
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        if isinstance(status, Exception):
            raise status
        return status

    def apply(self) -> None:
        """Record the call, and raise if scripted to."""
        self.applied = True
        if self.error:
            raise self.error


def run(steps, mode):
    reported: list[StepResult] = []
    results = run_steps(steps, mode, reported.append)
    assert results == reported
    return results


def test_ok_steps_are_not_applied():
    step = ScriptedStep("a", Status.ok("fine"))
    results = run([step], mode=Mode.INSTALL)
    assert not step.applied
    assert results[0].status.state is State.OK
    assert not results[0].changed


def test_change_is_applied_and_rechecked():
    step = ScriptedStep("a", Status.change("do it"), Status.ok("done"))
    results = run([step], mode=Mode.INSTALL)
    assert step.applied
    assert results[0].changed
    assert results[0].status.detail == "done"


def test_check_mode_never_applies():
    step = ScriptedStep("a", Status.change("do it"))
    results = run([step], mode=Mode.CHECK)
    assert not step.applied
    assert results[0].status.state is State.CHANGE


def test_failure_stops_later_steps():
    later = ScriptedStep("b", Status.ok("fine"))
    results = run([ScriptedStep("a", Status.fail("broken")), later], mode=Mode.INSTALL)
    assert [result.name for result in results] == ["a"]


def test_apply_error_becomes_failure():
    step = ScriptedStep("a", Status.change("do it"), error=StepError("nope"))
    results = run([step, ScriptedStep("b", Status.ok("x"))], mode=Mode.INSTALL)
    assert results[-1].status == Status.fail("nope")
    assert len(results) == 1


@pytest.mark.parametrize(
    "error",
    [
        StepError("no luck"),
        PermissionError(13, "Permission denied", "compose.yml"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    ],
)
def test_errors_become_failures_wherever_they_happen(error: Exception):
    change = Status.change("do it")
    for step in (
        ScriptedStep("check", error),
        ScriptedStep("apply", change, error=error),
        ScriptedStep("check again", change, error),
    ):
        [result] = run([step], mode=Mode.INSTALL)
        assert result == StepResult(step.name, Status.fail(str(error)))


def test_a_bug_in_a_step_is_not_hidden():
    with pytest.raises(KeyError):
        run([ScriptedStep("a", KeyError("oops"))], mode=Mode.CHECK)


def test_change_that_does_not_stick_fails():
    step = ScriptedStep("a", Status.change("do it"), Status.change("still"))
    results = run([step], mode=Mode.INSTALL)
    assert results[0].status.state is State.FAIL


def test_check_mode_skips_server_steps_after_a_pending_change():
    server_step = ScriptedStep("server", Status.fail("not running"), needs_server=True)
    results = run([ScriptedStep("a", Status.change("do it")), server_step], mode=Mode.CHECK)
    assert results[1].status.state is State.SKIP


def test_server_steps_run_when_nothing_is_pending():
    server_step = ScriptedStep("server", Status.ok("up"), needs_server=True)
    results = run([ScriptedStep("a", Status.ok("x")), server_step], mode=Mode.CHECK)
    assert results[1].status.state is State.OK


def test_doctor_mode_never_applies_and_skips_server_steps_after_a_change():
    step = ScriptedStep("a", Status.change("do it"))
    server_step = ScriptedStep("server", Status.ok("up"), needs_server=True)
    results = run([step, server_step], mode=Mode.DOCTOR)
    assert not step.applied
    assert results[1].status.state is State.SKIP


def test_doctor_mode_keeps_going_after_a_failure():
    later = ScriptedStep("b", Status.ok("fine"))
    results = run([ScriptedStep("a", Status.fail("broken")), later], mode=Mode.DOCTOR)
    assert [result.name for result in results] == ["a", "b"]


def test_only_install_applies_changes():
    assert [mode for mode in Mode if mode.applies_changes] == [Mode.INSTALL]
