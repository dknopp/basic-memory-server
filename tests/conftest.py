"""Shared fixtures: a fake command runner and settings rooted in a temporary folder."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from bm_server.config import Settings
from bm_server.runner import CommandResult


class FakeRunner:
    """Answers commands by their longest matching prefix and records every call."""

    def __init__(self, responses: dict[tuple[str, ...], CommandResult] | None = None) -> None:
        self.responses = dict(responses or {})
        self.calls: list[list[str]] = []

    def run(self, args: Sequence[str], cwd: Path | None = None, timeout: float | None = None) -> CommandResult:
        """Return the response registered for the longest prefix of `args`."""
        del cwd, timeout
        self.calls.append(list(args))
        for length in range(len(args), 0, -1):
            response = self.responses.get(tuple(args[:length]))
            if response is not None:
                return response
        return CommandResult(1, "", f"no fake response for {list(args)}")

    def called(self, *prefix: str) -> bool:
        """True if any call started with `prefix`."""
        return any(tuple(call[: len(prefix)]) == prefix for call in self.calls)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings whose files all live under tmp_path."""
    root = tmp_path / "server"
    root.mkdir()
    (root / "bm_bridge.py").write_text("# bridge\n", encoding="utf-8")
    return Settings(root=root, notes_dir=tmp_path / "notes", claude_dir=tmp_path / "claude")
