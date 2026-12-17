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
    def from_json(cls, listed: dict[str, Any], inspected: dict[str, Any] | None) -> Machine:
        """Build from a `machine list` entry and, when available, the `machine inspect` entry."""
        inspected = inspected or {}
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


def find_machine(runner: Runner) -> Machine | None:
    """The machine to use: the default one, else the first running one, else the first."""
    listed = runner.run(["podman", "machine", "list", "--format", "json"])
    if not listed.ok:
        return None
    try:
        chosen = _pick(json.loads(listed.stdout or "[]"))
    except ValueError:
        return None
    if chosen is None:
        return None
    inspected = runner.run(["podman", "machine", "inspect", chosen["Name"]])
    details = None
    if inspected.ok:
        with contextlib.suppress(ValueError, IndexError, TypeError):
            details = json.loads(inspected.stdout)[0]
    return Machine.from_json(chosen, details)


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
