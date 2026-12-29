"""Machine steps and the restart service, driven by a fake runner."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from conftest import GIB, MACHINE_LIST, FakeRunner, machine_entry, machine_responses

from bm_server.config import Settings
from bm_server.launch_agent import LoginAgent
from bm_server.machine_steps import MachineMemory, MachineRunning, RestartService, SharedFolders
from bm_server.platforms import NetworkMode, profile_for
from bm_server.runner import CommandResult
from bm_server.steps import Mode, State, run_steps

SSH = ("podman", "machine", "ssh", "m1")


def test_machine_missing_fails(settings: Settings) -> None:
    assert MachineRunning(FakeRunner(machine_responses()), settings).check().state is State.FAIL


def test_a_podman_failure_is_not_reported_as_a_missing_machine(settings: Settings) -> None:
    runner = FakeRunner({MACHINE_LIST: CommandResult(125, "", "Error: config is corrupt")})
    profile = profile_for("darwin")
    steps = [
        MachineRunning(runner, settings),
        MachineMemory(runner, settings),
        SharedFolders(runner, settings),
        RestartService(runner, profile),
        LoginAgent(runner, settings, user_id=501),
    ]
    results = run_steps(steps, Mode.DOCTOR, lambda _: None)
    assert [result.status.state for result in results] == [State.FAIL] * len(steps)
    for result in results:
        assert "config is corrupt" in result.status.detail
        assert "podman machine init" not in result.status.detail


def test_stopped_machine_is_started(settings: Settings) -> None:
    runner = FakeRunner(
        {**machine_responses(machine_entry(running=False)), ("podman", "machine", "start"): CommandResult(0)}
    )
    step = MachineRunning(runner, settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("podman", "machine", "start", "m1")


def test_rootless_warns_only_with_host_networking(settings: Settings) -> None:
    runner = FakeRunner(machine_responses(machine_entry(), rootful=False))
    assert MachineRunning(runner, settings).check().state is State.WARN
    published = replace(settings, network=NetworkMode.PUBLISHED)
    assert MachineRunning(runner, published).check().state is State.OK
    rootful = FakeRunner(machine_responses(machine_entry(), rootful=True))
    assert MachineRunning(rootful, settings).check().state is State.OK


def test_machine_memory_warns_when_low(settings: Settings) -> None:
    assert MachineMemory(FakeRunner(machine_responses(machine_entry())), settings).check().state is State.WARN
    roomy = FakeRunner(machine_responses(machine_entry(memory=4 * GIB)))
    assert MachineMemory(roomy, settings).check().state is State.OK


def test_machine_memory_changes_only_when_asked(settings: Settings) -> None:
    runner = FakeRunner({**machine_responses(machine_entry()), ("podman", "machine"): CommandResult(0)})
    step = MachineMemory(runner, replace(settings, machine_memory_mib=4096))
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("podman", "machine", "set", "--memory", "4096", "m1")


def visible(*folders: Path) -> dict[tuple[str, ...], CommandResult]:
    return {(*SSH, "test", "-d", folder.as_posix()): CommandResult(0) for folder in folders}


def test_shared_folders_ok(settings: Settings) -> None:
    folders = (settings.notes_dir, settings.claude_dir / "projects", settings.state_dir)
    runner = FakeRunner({**machine_responses(machine_entry(), rootful=False), **visible(*folders)})
    assert SharedFolders(runner, settings).check().state is State.OK


def test_shared_folders_fail_names_the_missing_folder(settings: Settings) -> None:
    runner = FakeRunner({**machine_responses(machine_entry(), rootful=False), **visible(settings.state_dir)})
    status = SharedFolders(runner, settings).check()
    assert status.state is State.FAIL
    assert str(settings.notes_dir) in status.detail
    assert "podman machine init -v" in status.detail


def test_restart_service_rootful_machine_uses_system_service() -> None:
    runner = FakeRunner(
        {
            **machine_responses(machine_entry(), rootful=True),
            (*SSH, "systemctl", "is-enabled"): CommandResult(1, "disabled\n"),
            (*SSH, "systemctl", "enable"): CommandResult(0),
        }
    )
    step = RestartService(runner, profile_for("win32"))
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called(*SSH, "systemctl", "enable", "podman-restart.service")
    assert not runner.called(*SSH, "sudo")


def test_restart_service_rootless_machine_needs_user_service_and_linger() -> None:
    runner = FakeRunner(
        {
            **machine_responses(machine_entry(), rootful=False, user="core"),
            (*SSH, "systemctl", "--user", "is-enabled"): CommandResult(0, "enabled\n"),
            (*SSH, "loginctl", "show-user", "core"): CommandResult(0, "Linger=no\n"),
            (*SSH, "systemctl", "--user", "enable"): CommandResult(0),
            (*SSH, "sudo", "loginctl", "enable-linger", "core"): CommandResult(0),
        }
    )
    step = RestartService(runner, profile_for("darwin"))
    status = step.check()
    assert status.state is State.CHANGE
    assert "lingering" in status.detail
    step.apply()
    assert runner.called(*SSH, "systemctl", "--user", "enable", "podman-restart.service")
    assert runner.called(*SSH, "sudo", "loginctl", "enable-linger", "core")


def test_restart_service_rootless_machine_ok() -> None:
    runner = FakeRunner(
        {
            **machine_responses(machine_entry(), rootful=False, user="core"),
            (*SSH, "systemctl", "--user", "is-enabled"): CommandResult(0, "enabled\n"),
            (*SSH, "loginctl", "show-user", "core"): CommandResult(0, "Linger=yes\n"),
        }
    )
    assert RestartService(runner, profile_for("darwin")).check().state is State.OK


def test_restart_service_on_linux_uses_this_users_systemd() -> None:
    runner = FakeRunner(
        {
            ("systemctl", "--user", "is-enabled"): CommandResult(0, "enabled\n"),
            ("loginctl", "show-user", "--property=Linger"): CommandResult(0, "Linger=yes\n"),
        }
    )
    assert RestartService(runner, profile_for("linux")).check().state is State.OK


def test_restart_service_without_machine_fails() -> None:
    assert RestartService(FakeRunner(machine_responses()), profile_for("darwin")).check().state is State.FAIL


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_restart_service_runs_ssh_from_a_scratch_folder(platform: str) -> None:
    runner = FakeRunner({**machine_responses(machine_entry(), rootful=platform == "win32"), SSH: CommandResult(0)})
    RestartService(runner, profile_for(platform)).check()
    calls = zip(runner.calls, runner.folders, strict=True)
    ssh_folders = [folder for call, folder in calls if call[:3] == list(SSH[:3])]
    assert ssh_folders
    assert all(folder is not None for folder in ssh_folders)
