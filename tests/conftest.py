"""Shared fixtures: a fake command runner and settings rooted in a temporary folder."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from bm_server.config import Settings
from bm_server.runner import CommandResult


class FakeRunner:
    """Answers commands by their longest matching prefix and records every call."""

    def __init__(self, responses: dict[tuple[str, ...], CommandResult] | None = None) -> None:
        self.responses = dict(responses or {})
        self.calls: list[list[str]] = []
        self.folders: list[Path | None] = []

    def run(self, args: Sequence[str], cwd: Path | None = None, timeout: float | None = None) -> CommandResult:
        """Return the response registered for the longest prefix of `args`."""
        del timeout
        self.calls.append(list(args))
        self.folders.append(cwd)
        for length in range(len(args), 0, -1):
            response = self.responses.get(tuple(args[:length]))
            if response is not None:
                return response
        return CommandResult(1, "", f"no fake response for {list(args)}")

    def called(self, *prefix: str) -> bool:
        """True if any call started with `prefix`."""
        return any(tuple(call[: len(prefix)]) == prefix for call in self.calls)


GIB = 1024**3
MACHINE_LIST = ("podman", "machine", "list")
MACHINE_INSPECT = ("podman", "machine", "inspect")


def machine_entry(
    name: str = "m1", running: bool = True, default: bool = False, memory: int = 2 * GIB
) -> dict[str, Any]:
    """One `podman machine list --format json` entry."""
    return {"Name": name, "Running": running, "Default": default, "Memory": str(memory), "VMType": "wsl"}


def machine_responses(
    *entries: dict[str, Any], rootful: bool = True, user: str = "user"
) -> dict[tuple[str, ...], CommandResult]:
    """Fake responses for `podman machine list` and `podman machine inspect`."""
    inspected = [{"Rootful": rootful, "SSHConfig": {"RemoteUsername": user}}]
    return {
        MACHINE_LIST: CommandResult(0, json.dumps(list(entries))),
        MACHINE_INSPECT: CommandResult(0, json.dumps(inspected)),
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings whose files all live under tmp_path; no older install to carry over."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    return Settings(
        state_dir=state_dir,
        notes_dir=tmp_path / "notes",
        claude_dir=tmp_path / "claude",
        local_cli_config=tmp_path / "basic-memory-config.json",
    )
