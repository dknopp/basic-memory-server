"""run_steps: check, apply, re-check, stop on failure, skip in check mode."""

from __future__ import annotations

from bm_server.steps import State, Status, StepError, StepResult, run_steps


class ScriptedStep:
    """A step whose check() returns the given statuses in turn."""

    def __init__(self, name: str, *statuses: Status, error: str | None = None, needs_server: bool = False) -> None:
        self.name = name
        self.statuses = list(statuses)
        self.error = error
        self.applied = False
        self.needs_running_server = needs_server

    def check(self) -> Status:
        """Next scripted status; the last one repeats."""
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def apply(self) -> None:
        """Record the call, and raise if scripted to."""
        self.applied = True
        if self.error:
            raise StepError(self.error)


def run(steps, apply_changes):
    reported: list[StepResult] = []
    results = run_steps(steps, apply_changes, reported.append)
    assert results == reported
    return results


def test_ok_steps_are_not_applied():
    step = ScriptedStep("a", Status.ok("fine"))
    results = run([step], apply_changes=True)
    assert not step.applied
    assert results[0].status.state is State.OK
    assert not results[0].changed


def test_change_is_applied_and_rechecked():
    step = ScriptedStep("a", Status.change("do it"), Status.ok("done"))
    results = run([step], apply_changes=True)
    assert step.applied
    assert results[0].changed
    assert results[0].status.detail == "done"


def test_check_mode_never_applies():
    step = ScriptedStep("a", Status.change("do it"))
    results = run([step], apply_changes=False)
    assert not step.applied
    assert results[0].status.state is State.CHANGE


def test_failure_stops_later_steps():
    later = ScriptedStep("b", Status.ok("fine"))
    results = run([ScriptedStep("a", Status.fail("broken")), later], apply_changes=True)
    assert [result.name for result in results] == ["a"]


def test_apply_error_becomes_failure():
    step = ScriptedStep("a", Status.change("do it"), error="nope")
    results = run([step, ScriptedStep("b", Status.ok("x"))], apply_changes=True)
    assert results[-1].status == Status.fail("nope")
    assert len(results) == 1


def test_change_that_does_not_stick_fails():
    step = ScriptedStep("a", Status.change("do it"), Status.change("still"))
    results = run([step], apply_changes=True)
    assert results[0].status.state is State.FAIL


def test_check_mode_skips_server_steps_after_a_pending_change():
    server_step = ScriptedStep("server", Status.fail("not running"), needs_server=True)
    results = run([ScriptedStep("a", Status.change("do it")), server_step], apply_changes=False)
    assert results[1].status.state is State.SKIP


def test_server_steps_run_when_nothing_is_pending():
    server_step = ScriptedStep("server", Status.ok("up"), needs_server=True)
    results = run([ScriptedStep("a", Status.ok("x")), server_step], apply_changes=False)
    assert results[1].status.state is State.OK
