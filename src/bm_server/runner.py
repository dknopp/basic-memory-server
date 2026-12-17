"""Run external commands; steps take a Runner so tests can replace it."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

COMMAND_NOT_FOUND = 127


@dataclass(frozen=True)
class CommandResult:
    """Exit code and output of one command."""

    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        """True when the command exited with 0."""
        return self.returncode == 0

    def output(self) -> str:
        """Stdout and stderr together, trimmed, for error messages."""
        return "\n".join(part.strip() for part in (self.stdout, self.stderr) if part.strip())

    def summary(self, lines: int = 8) -> str:
        """The last few lines of output, for error messages."""
        return "\n".join(self.output().splitlines()[-lines:])


class Runner(Protocol):
    """Runs a command and returns its result; never raises for a missing program."""

    def run(self, args: Sequence[str], cwd: Path | None = None, timeout: float | None = None) -> CommandResult:
        """Run `args` and capture its output."""


class SubprocessRunner:
    """Runner backed by subprocess.run."""

    def run(self, args: Sequence[str], cwd: Path | None = None, timeout: float | None = 600) -> CommandResult:
        """Run `args` and capture its output as UTF-8 text."""
        try:
            completed = subprocess.run(  # noqa: PLW1510 - the exit code is returned, not checked
                list(args),
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as error:
            return CommandResult(COMMAND_NOT_FOUND, "", str(error))
        except subprocess.TimeoutExpired:
            return CommandResult(1, "", f"timed out after {timeout} s: {' '.join(args)}")
        return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")
