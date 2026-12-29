"""The Podman machine: finding it, reading its state, and running commands inside it."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bm_server.runner import CommandResult, Runner
from bm_server.steps import StepError

MIB = 1024 * 1024


@dataclass(frozen=True)
class Machine:
    """One Podman machine, as `podman machine list` and `inspect` describe it."""

    name: str
    running: bool
    memory_mib: int
    rootful: bool
    ssh_user: str
    vm_type: str = ""

    @classmethod
    def from_json(cls, listed: dict[str, Any], inspected: dict[str, Any]) -> Machine:
        """Build from the machine's `machine list` and `machine inspect` entries."""
        return cls(
            name=listed["Name"],
            running=bool(listed.get("Running")),
            memory_mib=int(listed.get("Memory") or 0) // MIB,
            rootful=bool(inspected.get("Rootful", False)),
            ssh_user=str(inspected.get("SSHConfig", {}).get("RemoteUsername") or listed.get("RemoteUsername") or ""),
            vm_type=str(listed.get("VMType", "")),
        )

    def ssh(self, *command: str) -> list[str]:
        """The command line that runs `command` inside the machine (as root when rootful)."""
        return ["podman", "machine", "ssh", self.name, *command]

    def systemctl(self, *args: str) -> list[str]:
        """systemctl inside the machine: the system manager when rootful, the user's otherwise."""
        scope = [] if self.rootful else ["--user"]
        return self.ssh("systemctl", *scope, *args)


def _pick(machines: list[dict[str, Any]]) -> dict[str, Any] | None:
    for candidates in (
        [entry for entry in machines if entry.get("Default")],
        [entry for entry in machines if entry.get("Running")],
        machines,
    ):
        if candidates:
            return candidates[0]
    return None


def _read_json_list(runner: Runner, command: list[str]) -> list[dict[str, Any]]:
    """The JSON list of objects a Podman command prints; StepError, never a guess, if it can't be read."""
    action = " ".join(command[:3])
    result = runner.run(command)
    if not result.ok:
        raise StepError(f"{action} failed:\n{result.summary()}")
    unreadable = f"{action} printed something other than a JSON list:\n{result.stdout[:200]}"
    try:
        entries = json.loads(result.stdout.strip() or "[]")
    except ValueError as error:
        raise StepError(unreadable) from error
    if entries is None:  # how Go prints an empty list
        return []
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise StepError(unreadable)
    return entries


def find_machine(runner: Runner) -> Machine | None:
    """The machine to use: the default one, else the first running one, else the first; None if there is none.

    Raises StepError with Podman's own message if Podman can't list or inspect its machines.
    """
    chosen = _pick(_read_json_list(runner, ["podman", "machine", "list", "--format", "json"]))
    if chosen is None:
        return None
    inspected = _read_json_list(runner, ["podman", "machine", "inspect", chosen["Name"]])
    if not inspected:
        raise StepError(f"podman machine inspect printed nothing about {chosen['Name']}")
    return Machine.from_json(chosen, inspected[0])


def remove_reserved_name_file(path: Path) -> None:
    """Delete a file with a Windows device name such as NUL, which only the \\\\?\\ prefix can reach."""
    target = f"\\\\?\\{path}" if os.name == "nt" else str(path)
    with contextlib.suppress(OSError):
        os.remove(target)  # noqa: PTH107 - pathlib cannot address device names


def run_in_machine(runner: Runner, command: Sequence[str]) -> CommandResult:
    """Run a `podman machine ssh` command from a throwaway folder.

    On Windows, `podman machine ssh` writes the machine's host key to a file named NUL in the
    current folder (its /dev/null stand-in); the folder and that file are removed afterwards.
    """
    with tempfile.TemporaryDirectory(prefix="bm-server-", ignore_cleanup_errors=True) as scratch:
        result = runner.run(command, cwd=Path(scratch))
        remove_reserved_name_file(Path(scratch) / "NUL")
    return result


def machine_sees(runner: Runner, machine: Machine, folder: Path) -> bool:
    """True if `folder` exists at the same path inside the machine, so it can be bind-mounted."""
    return run_in_machine(runner, machine.ssh("test", "-d", folder.as_posix())).ok
