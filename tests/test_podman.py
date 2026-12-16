"""Podman steps, driven by a fake runner."""

from __future__ import annotations

import json
import os
from dataclasses import replace

from conftest import FakeRunner

from bm_server.files import render_compose
from bm_server.podman import (
    Containers,
    MachineMemory,
    MachineRunning,
    PodmanInstalled,
    RestartService,
    ServerReady,
    find_machine,
    remove_reserved_name_file,
)
from bm_server.runner import CommandResult
from bm_server.steps import State

GIB = 1024**3


def machines(*entries: dict) -> CommandResult:
    return CommandResult(0, json.dumps(list(entries)))


def machine(name="m1", running=True, default=False, memory=2 * GIB) -> dict:
    return {"Name": name, "Running": running, "Default": default, "Memory": str(memory)}


MACHINE_LIST = ("podman", "machine", "list")
INSPECT_FORMAT = '{{.State.Status}} {{index .Config.Labels "com.docker.compose.config-hash"}}'


def test_find_machine_prefers_default_then_running():
    runner = FakeRunner({MACHINE_LIST: machines(machine("a", running=False), machine("b"))})
    assert find_machine(runner)["Name"] == "b"
    runner = FakeRunner({MACHINE_LIST: machines(machine("a", running=False, default=True), machine("b"))})
    assert find_machine(runner)["Name"] == "a"
    assert find_machine(FakeRunner({MACHINE_LIST: machines()})) is None


def test_podman_installed():
    runner = FakeRunner(
        {("podman", "--version"): CommandResult(0, "podman version 6\n"), ("podman", "compose"): CommandResult(0)}
    )
    assert PodmanInstalled(runner, "win32").check().state is State.OK
    assert PodmanInstalled(FakeRunner(), "win32").check().state is State.FAIL
    assert PodmanInstalled(runner, "darwin").check().state is State.FAIL


def test_podman_without_compose_fails():
    runner = FakeRunner({("podman", "--version"): CommandResult(0, "podman version 6\n")})
    assert PodmanInstalled(runner, "linux").check().state is State.FAIL


def test_machine_running_states():
    assert MachineRunning(FakeRunner({MACHINE_LIST: machines()})).check().state is State.FAIL
    stopped = FakeRunner(
        {MACHINE_LIST: machines(machine(running=False)), ("podman", "machine", "start"): CommandResult(0)}
    )
    step = MachineRunning(stopped)
    assert step.check().state is State.CHANGE
    step.apply()
    assert stopped.called("podman", "machine", "start", "m1")
    rootful = FakeRunner(
        {MACHINE_LIST: machines(machine()), ("podman", "machine", "inspect"): CommandResult(0, '[{"Rootful": true}]')}
    )
    assert MachineRunning(rootful).check().state is State.OK
    rootless = FakeRunner(
        {MACHINE_LIST: machines(machine()), ("podman", "machine", "inspect"): CommandResult(0, '[{"Rootful": false}]')}
    )
    assert MachineRunning(rootless).check().state is State.WARN


def test_machine_memory_warns_when_low(settings):
    runner = FakeRunner({MACHINE_LIST: machines(machine(memory=2 * GIB))})
    assert MachineMemory(runner, settings).check().state is State.WARN
    runner = FakeRunner({MACHINE_LIST: machines(machine(memory=4 * GIB))})
    assert MachineMemory(runner, settings).check().state is State.OK


def test_machine_memory_changes_only_when_asked(settings):
    wanted = replace(settings, machine_memory_mib=4096)
    runner = FakeRunner({MACHINE_LIST: machines(machine(memory=2 * GIB)), ("podman", "machine"): CommandResult(0)})
    step = MachineMemory(runner, wanted)
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("podman", "machine", "set", "--memory", "4096", "m1")


def compose_runner(settings, server_hash="h1", pg_hash="h2", server_status="running") -> FakeRunner:
    compose = ("podman", "compose", "-p", "basic-memory-server", "-f", str(settings.compose_file))
    inspect = ("podman", "inspect", "--format", INSPECT_FORMAT)
    return FakeRunner(
        {
            (*compose, "config"): CommandResult(0, "basic-memory h1\npostgres h2\n"),
            (*compose, "up"): CommandResult(0),
            (*inspect, "basic-memory"): CommandResult(0, f"{server_status} {server_hash}\n"),
            (*inspect, "basic-memory-postgres"): CommandResult(0, f"running {pg_hash}\n"),
        }
    )


def write_compose(settings):
    settings.compose_file.write_text(render_compose(settings), encoding="utf-8")


def test_containers_up_to_date(settings):
    write_compose(settings)
    assert Containers(compose_runner(settings), settings).check().state is State.OK


def test_containers_out_of_date_or_stopped(settings):
    write_compose(settings)
    assert Containers(compose_runner(settings, server_hash="old"), settings).check().state is State.CHANGE
    assert Containers(compose_runner(settings, server_status="exited"), settings).check().state is State.CHANGE


def test_containers_change_when_compose_file_differs(settings):
    settings.compose_file.write_text("old\n", encoding="utf-8")
    assert Containers(compose_runner(settings), settings).check().state is State.CHANGE


def test_containers_apply_runs_compose_up(settings):
    write_compose(settings)
    runner = compose_runner(settings)
    Containers(runner, settings).apply()
    assert runner.called("podman", "compose", "-p", "basic-memory-server", "-f", str(settings.compose_file), "up", "-d")


def test_server_ready_waits_for_postgres(settings, monkeypatch):
    monkeypatch.setattr("bm_server.podman.endpoint_answers", lambda url: True)
    unhealthy = FakeRunner({("podman", "inspect"): CommandResult(0, "starting\n")})
    assert ServerReady(unhealthy, settings).check().state is State.CHANGE
    healthy = FakeRunner({("podman", "inspect"): CommandResult(0, "healthy\n")})
    assert ServerReady(healthy, settings).check().state is State.OK


def test_server_ready_times_out(settings, monkeypatch):
    monkeypatch.setattr("bm_server.podman.endpoint_answers", lambda url: False)
    monkeypatch.setattr("bm_server.podman.POLL_SECONDS", 0)
    runner = FakeRunner({("podman", "inspect"): CommandResult(0, "healthy\n")})
    step = ServerReady(runner, replace(settings, ready_timeout_seconds=0))
    try:
        step.apply()
    except Exception as error:  # noqa: BLE001
        assert "not answering" in str(error)
    else:
        raise AssertionError("expected a timeout")


def test_restart_service_in_machine():
    runner = FakeRunner(
        {
            MACHINE_LIST: machines(machine()),
            ("podman", "machine", "ssh", "m1", "systemctl", "is-enabled"): CommandResult(1, "disabled\n"),
            ("podman", "machine", "ssh", "m1", "systemctl", "enable"): CommandResult(0),
        }
    )
    step = RestartService(runner, uses_machine=True)
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("podman", "machine", "ssh", "m1", "systemctl", "enable", "podman-restart.service")


def test_restart_service_on_linux_uses_user_systemd():
    runner = FakeRunner({("systemctl", "--user", "is-enabled"): CommandResult(0, "enabled\n")})
    assert RestartService(runner, uses_machine=False).check().state is State.OK


def test_remove_reserved_name_file(tmp_path):
    target = tmp_path / "NUL"
    raw_path = f"\\\\?\\{target}" if os.name == "nt" else str(target)
    with open(raw_path, "w", encoding="utf-8") as handle:  # noqa: PTH123 - pathlib cannot address NUL
        handle.write("[localhost]:1 ssh-ed25519 key\n")
    remove_reserved_name_file(target)
    assert not os.path.exists(raw_path)  # noqa: PTH110
    remove_reserved_name_file(target)  # a missing file is fine
