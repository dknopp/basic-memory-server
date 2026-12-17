"""The Machine value object, finding the machine, and running commands inside it."""

from __future__ import annotations

import os
from pathlib import Path

from conftest import GIB, MACHINE_INSPECT, MACHINE_LIST, FakeRunner, machine_entry, machine_responses

from bm_server.machine import Machine, find_machine, machine_sees, remove_reserved_name_file, run_in_machine
from bm_server.runner import CommandResult

FOUR_GIB_IN_MIB = 4096

# Shapes as Podman reports them: WSL on Windows (rootful), applehv on macOS (rootless).
WINDOWS_LIST = {"Name": "podman-machine-default", "Running": True, "Memory": "2147483648", "VMType": "wsl"}
WINDOWS_INSPECT = {"Name": "podman-machine-default", "Rootful": True, "SSHConfig": {"RemoteUsername": "user"}}
MACOS_LIST = {"Name": "podman-machine-default", "Running": True, "Memory": "4294967296", "VMType": "applehv"}
MACOS_INSPECT = {"Name": "podman-machine-default", "Rootful": False, "SSHConfig": {"RemoteUsername": "core"}}


def test_from_json_windows() -> None:
    machine = Machine.from_json(WINDOWS_LIST, WINDOWS_INSPECT)
    assert machine == Machine("podman-machine-default", True, 2048, True, "user", "wsl")


def test_from_json_macos() -> None:
    machine = Machine.from_json(MACOS_LIST, MACOS_INSPECT)
    assert machine.memory_mib == FOUR_GIB_IN_MIB
    assert not machine.rootful
    assert machine.ssh_user == "core"


def test_from_json_without_inspect_assumes_rootless() -> None:
    assert not Machine.from_json(MACOS_LIST, None).rootful


def test_ssh_and_systemctl() -> None:
    rootful = Machine.from_json(WINDOWS_LIST, WINDOWS_INSPECT)
    rootless = Machine.from_json(MACOS_LIST, MACOS_INSPECT)
    assert rootful.ssh("true") == ["podman", "machine", "ssh", "podman-machine-default", "true"]
    assert rootful.systemctl("is-enabled", "x")[-3:] == ["systemctl", "is-enabled", "x"]
    assert rootless.systemctl("is-enabled", "x")[-4:] == ["systemctl", "--user", "is-enabled", "x"]


def test_find_machine_prefers_default_then_running() -> None:
    runner = FakeRunner(machine_responses(machine_entry("a", running=False), machine_entry("b")))
    assert find_machine(runner).name == "b"
    runner = FakeRunner(machine_responses(machine_entry("a", running=False, default=True), machine_entry("b")))
    assert find_machine(runner).name == "a"
    assert find_machine(FakeRunner(machine_responses())) is None


def test_find_machine_reads_memory_and_rootful() -> None:
    runner = FakeRunner(machine_responses(machine_entry(memory=4 * GIB), rootful=False, user="core"))
    machine = find_machine(runner)
    assert machine.memory_mib == FOUR_GIB_IN_MIB
    assert not machine.rootful
    assert machine.ssh_user == "core"


def test_find_machine_survives_bad_inspect_output() -> None:
    runner = FakeRunner(
        {MACHINE_LIST: machine_responses(machine_entry())[MACHINE_LIST], MACHINE_INSPECT: CommandResult(0, "not json")}
    )
    assert find_machine(runner).name == "m1"


def test_find_machine_without_podman() -> None:
    assert find_machine(FakeRunner()) is None


def test_run_in_machine_uses_a_scratch_folder_that_is_removed() -> None:
    runner = FakeRunner({("podman", "machine", "ssh"): CommandResult(0, "ok\n")})
    result = run_in_machine(runner, ["podman", "machine", "ssh", "m1", "true"])
    assert result.ok
    scratch = runner.folders[-1]
    assert scratch is not None
    assert not scratch.exists()


def test_machine_sees() -> None:
    machine = Machine.from_json(MACOS_LIST, MACOS_INSPECT)
    test_notes = ("podman", "machine", "ssh", machine.name, "test", "-d", "/Users/someone/notes")
    runner = FakeRunner({test_notes: CommandResult(0)})
    assert machine_sees(runner, machine, Path("/Users/someone/notes"))
    assert not machine_sees(runner, machine, Path("/Volumes/data/notes"))


def test_remove_reserved_name_file(tmp_path: Path) -> None:
    target = tmp_path / "NUL"
    raw_path = f"\\\\?\\{target}" if os.name == "nt" else str(target)
    with open(raw_path, "w", encoding="utf-8") as handle:  # noqa: PTH123 - pathlib cannot address NUL
        handle.write("[localhost]:1 ssh-ed25519 key\n")
    remove_reserved_name_file(target)
    assert not os.path.exists(raw_path)  # noqa: PTH110
    remove_reserved_name_file(target)  # a missing file is fine
