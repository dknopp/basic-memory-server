"""Steps that check and drive Podman: the machine, the containers and the restart service."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from bm_server.config import (
    COMPOSE_PROJECT,
    POSTGRES_CONTAINER,
    RECOMMENDED_MACHINE_MEMORY_MIB,
    SERVER_CONTAINER,
    Settings,
)
from bm_server.files import render_compose
from bm_server.mcp_client import endpoint_answers
from bm_server.runner import CommandResult, Runner
from bm_server.steps import Status, StepError

RESTART_SERVICE = "podman-restart.service"
COMPOSE_SERVICES = {"postgres": POSTGRES_CONTAINER, "basic-memory": SERVER_CONTAINER}
MIB = 1024 * 1024
POLL_SECONDS = 2.0


def find_machine(runner: Runner) -> dict[str, Any] | None:
    """The Podman machine to use: the default one, else the only or first running one."""
    result = runner.run(["podman", "machine", "list", "--format", "json"])
    if not result.ok:
        return None
    try:
        machines = json.loads(result.stdout or "[]")
    except ValueError:
        return None
    if not machines:
        return None
    for preferred in (
        [machine for machine in machines if machine.get("Default")],
        [machine for machine in machines if machine.get("Running")],
        machines,
    ):
        if preferred:
            return preferred[0]
    return None


def remove_reserved_name_file(path: Path) -> None:
    """Delete a file with a Windows device name such as NUL, which only the \\\\?\\ prefix can reach."""
    target = f"\\\\?\\{path}" if os.name == "nt" else str(path)
    with contextlib.suppress(OSError):
        os.remove(target)  # noqa: PTH107 - pathlib cannot address device names


def _tail(text: str, lines: int = 8) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


class PodmanInstalled:
    """Podman and a compose provider are on PATH."""

    name = "Podman"

    def __init__(self, runner: Runner, platform: str) -> None:
        self.runner = runner
        self.platform = platform

    def check(self) -> Status:
        """FAIL if Podman or compose is missing, or on macOS, where host networking stays inside the VM."""
        if self.platform == "darwin":
            return Status.fail("macOS is not supported: host networking stays inside the Podman VM")
        version = self.runner.run(["podman", "--version"])
        if not version.ok:
            return Status.fail("podman not found: install Podman (Podman Desktop on Windows) and run again")
        compose = self.runner.run(["podman", "compose", "version"])
        if not compose.ok:
            return Status.fail("`podman compose` does not work: install docker-compose or podman-compose")
        return Status.ok(version.stdout.strip())

    def apply(self) -> None:
        """Nothing to apply; check() fails instead."""


class MachineRunning:
    """The Podman machine exists, is rootful, and is running (Windows only)."""

    name = "Podman machine"

    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    def check(self) -> Status:
        """CHANGE if the machine is stopped; FAIL if there is none."""
        machine = find_machine(self.runner)
        if machine is None:
            return Status.fail("no Podman machine: run `podman machine init --rootful --now`, then run again")
        name = machine["Name"]
        if not machine.get("Running"):
            return Status.change(f"start {name}")
        inspect = self.runner.run(["podman", "machine", "inspect", name])
        if inspect.ok:
            try:
                rootful = json.loads(inspect.stdout)[0].get("Rootful", False)
            except (ValueError, IndexError, AttributeError):
                rootful = True
            if not rootful:
                return Status.warn(f"{name} is running but rootless; this setup was tested rootful")
        return Status.ok(f"{name} running")

    def apply(self) -> None:
        """Start the machine."""
        machine = find_machine(self.runner)
        if machine is None:
            raise StepError("no Podman machine")
        result = self.runner.run(["podman", "machine", "start", machine["Name"]], timeout=300)
        if not result.ok:
            raise StepError(f"podman machine start failed:\n{_tail(result.output())}")


class MachineMemory:
    """The machine's memory: changed only when --machine-memory is given, otherwise a warning if low."""

    name = "Machine memory"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def _current_mib(self) -> tuple[str, int] | None:
        machine = find_machine(self.runner)
        if machine is None:
            return None
        return machine["Name"], int(machine.get("Memory", 0)) // MIB

    def check(self) -> Status:
        """CHANGE if --machine-memory differs from the machine; WARN below the recommended size."""
        current = self._current_mib()
        if current is None:
            return Status.fail("no Podman machine")
        name, memory_mib = current
        wanted = self.settings.machine_memory_mib
        if wanted is not None and wanted != memory_mib:
            return Status.change(
                f"set {name} from {memory_mib} to {wanted} MiB (stops the machine and its containers briefly)"
            )
        if memory_mib < RECOMMENDED_MACHINE_MEMORY_MIB:
            return Status.warn(
                f"{memory_mib} MiB; use --machine-memory {RECOMMENDED_MACHINE_MEMORY_MIB} "
                "if other containers (such as MongoDB) share the machine"
            )
        return Status.ok(f"{memory_mib} MiB")

    def apply(self) -> None:
        """Stop the machine, set its memory, and start it again."""
        current = self._current_mib()
        if current is None:
            raise StepError("no Podman machine")
        name = current[0]
        for args in (
            ["podman", "machine", "stop", name],
            ["podman", "machine", "set", "--memory", str(self.settings.machine_memory_mib), name],
            ["podman", "machine", "start", name],
        ):
            result = self.runner.run(args, timeout=300)
            if not result.ok:
                raise StepError(f"{' '.join(args)} failed:\n{_tail(result.output())}")


class Containers:
    """Both containers run with the configuration in compose.yml (compared by compose's config hash)."""

    name = "Containers"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def _compose(self, *args: str) -> list[str]:
        return ["podman", "compose", "-p", COMPOSE_PROJECT, "-f", str(self.settings.compose_file), *args]

    def _expected_hashes(self) -> dict[str, str] | None:
        result = self.runner.run(self._compose("config", "--hash=*"), cwd=self.settings.root)
        if not result.ok:
            return None
        hashes = {}
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) == 2:  # noqa: PLR2004 - "service hash"
                hashes[parts[0]] = parts[1]
        return hashes

    def _container_state(self, container: str) -> tuple[str, str] | None:
        result = self.runner.run(
            [
                "podman",
                "inspect",
                "--format",
                '{{.State.Status}} {{index .Config.Labels "com.docker.compose.config-hash"}}',
                container,
            ]
        )
        if not result.ok:
            return None
        status, _, config_hash = result.stdout.strip().partition(" ")
        return status, config_hash

    def check(self) -> Status:
        """CHANGE if a container is missing, stopped, or built from an older compose.yml."""
        if not self.settings.compose_file.exists():
            return Status.change("create and start the containers")
        if self.settings.compose_file.read_text(encoding="utf-8") != render_compose(self.settings):
            return Status.change("podman compose up -d, to apply the new compose.yml")
        expected = self._expected_hashes()
        if expected is None:
            return Status.change("start the containers (compose could not read compose.yml yet)")
        problems = []
        for service, container in COMPOSE_SERVICES.items():
            state = self._container_state(container)
            if state is None:
                problems.append(f"{container} missing")
            elif state[0] != "running":
                problems.append(f"{container} {state[0]}")
            elif expected.get(service) and state[1] != expected[service]:
                problems.append(f"{container} out of date")
        if problems:
            return Status.change(f"podman compose up -d ({', '.join(problems)})")
        return Status.ok(f"{SERVER_CONTAINER} and {POSTGRES_CONTAINER} running, up to date")

    def apply(self) -> None:
        """Run `podman compose up -d`, which pulls images and recreates changed containers."""
        result = self.runner.run(self._compose("up", "-d"), cwd=self.settings.root, timeout=1800)
        if not result.ok:
            raise StepError(f"podman compose up failed:\n{_tail(result.output())}")


class ServerReady:
    """Postgres reports healthy and the MCP endpoint answers."""

    name = "Server ready"
    needs_running_server = True

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def _problem(self) -> str | None:
        health = self.runner.run(["podman", "inspect", "--format", "{{.State.Health.Status}}", POSTGRES_CONTAINER])
        if health.stdout.strip() != "healthy":
            return f"Postgres is {health.stdout.strip() or 'not running'}"
        if not endpoint_answers(self.settings.mcp_url):
            return f"{self.settings.mcp_url} is not answering"
        return None

    def check(self) -> Status:
        """CHANGE (wait) while either is not ready."""
        problem = self._problem()
        if problem:
            return Status.change(f"wait: {problem}")
        return Status.ok(f"Postgres healthy, {self.settings.mcp_url} answering")

    def apply(self) -> None:
        """Poll until ready or the timeout passes."""
        deadline = time.monotonic() + self.settings.ready_timeout_seconds
        problem = self._problem()
        while problem and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)
            problem = self._problem()
        if problem:
            raise StepError(
                f"not ready after {self.settings.ready_timeout_seconds:.0f} s: {problem}. "
                f"See `podman logs {SERVER_CONTAINER}`"
            )


class RestartService:
    """podman-restart.service is enabled, so restart=always containers come back after a reboot."""

    name = "Restart at boot"

    def __init__(self, runner: Runner, uses_machine: bool) -> None:
        self.runner = runner
        self.uses_machine = uses_machine

    def _systemctl(self, *args: str) -> list[str]:
        if self.uses_machine:
            machine = find_machine(self.runner)
            name = machine["Name"] if machine else ""
            return ["podman", "machine", "ssh", name, "systemctl", *args]
        return ["systemctl", "--user", *args]

    def _run_systemctl(self, *args: str) -> CommandResult:
        if not self.uses_machine:
            return self.runner.run(self._systemctl(*args))
        # On Windows, `podman machine ssh` writes the machine's host key to a file named NUL in the
        # current folder (its /dev/null stand-in), so run it in a throwaway folder.
        with tempfile.TemporaryDirectory(prefix="bm-server-", ignore_cleanup_errors=True) as scratch:
            result = self.runner.run(self._systemctl(*args), cwd=Path(scratch))
            remove_reserved_name_file(Path(scratch) / "NUL")
        return result

    def check(self) -> Status:
        """CHANGE if the service is not enabled."""
        result = self._run_systemctl("is-enabled", RESTART_SERVICE)
        if result.stdout.strip() == "enabled":
            where = "in the Podman machine" if self.uses_machine else "for this user (needs `loginctl enable-linger`)"
            return Status.ok(f"{RESTART_SERVICE} enabled {where}")
        return Status.change(f"enable {RESTART_SERVICE}")

    def apply(self) -> None:
        """Enable the service."""
        result = self._run_systemctl("enable", RESTART_SERVICE)
        if not result.ok:
            raise StepError(f"could not enable {RESTART_SERVICE}:\n{_tail(result.output())}")
