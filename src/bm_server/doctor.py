"""Read-only diagnostics for `bm-server --doctor`: container logs, Basic Memory's own doctor, the hook bridge."""

from __future__ import annotations

import re
import shlex

from bm_server.claude import configured_bm_bin
from bm_server.config import SERVER_CONTAINER, Settings
from bm_server.runner import Runner
from bm_server.steps import Status, StepError

LOG_LINES = 200
ERROR_PATTERN = re.compile(r"\b(ERROR|CRITICAL|Traceback)\b")


class ContainerLogs:
    """Recent server log lines with errors."""

    name = "Server log errors"

    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    def check(self) -> Status:
        """WARN with the count and the latest error line among the last LOG_LINES lines."""
        result = self.runner.run(["podman", "logs", "--tail", str(LOG_LINES), SERVER_CONTAINER])
        if not result.ok:
            return Status.warn(f"could not read logs: {result.summary(2)}")
        errors = [line.strip() for line in result.output().splitlines() if ERROR_PATTERN.search(line)]
        if errors:
            return Status.warn(f"{len(errors)} error line(s) in the last {LOG_LINES}; latest: {errors[-1][:200]}")
        return Status.ok(f"no errors in the last {LOG_LINES} lines")

    def apply(self) -> None:
        """Read-only."""


class ContainerDoctor:
    """`basic-memory doctor` inside the server container."""

    name = "basic-memory doctor"

    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    def check(self) -> Status:
        """OK if Basic Memory reports no problems; WARN with its report otherwise."""
        result = self.runner.run(["podman", "exec", SERVER_CONTAINER, "basic-memory", "doctor"], timeout=300)
        if result.ok:
            return Status.ok(result.summary(1) or "no problems reported")
        return Status.warn(f"reported problems:\n{result.summary(15)}")

    def apply(self) -> None:
        """Read-only."""


class BridgeAnswers:
    """The command in BM_BIN reaches Basic Memory in the container, as the plugin's hooks will."""

    name = "Hook bridge answers"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def check(self) -> Status:
        """FAIL if BM_BIN is unset or its command can't reach the container."""
        try:
            bm_bin = configured_bm_bin(self.settings)
        except StepError as error:
            return Status.fail(str(error))
        if bm_bin is None:
            return Status.fail("BM_BIN is not set, so the plugin's hooks run the local CLI instead")
        try:
            command = shlex.split(bm_bin, posix=True)
        except ValueError as error:
            return Status.fail(f"BM_BIN is not a valid command line ({error}): {bm_bin}")
        result = self.runner.run([*command, "--version"], timeout=120)
        if result.ok:
            return Status.ok(result.summary(1))
        return Status.fail(f"`{bm_bin} --version` failed:\n{result.summary()}")

    def apply(self) -> None:
        """Read-only."""
