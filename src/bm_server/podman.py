"""Steps that check and drive Podman itself: the CLI, the containers and the server."""

from __future__ import annotations

import time

from bm_server.config import (
    COMPOSE_PROJECT,
    POSTGRES_CONTAINER,
    SERVER_CONTAINER,
    Settings,
)
from bm_server.files import render_compose
from bm_server.mcp_client import endpoint_answers
from bm_server.runner import Runner
from bm_server.steps import Status, StepError

COMPOSE_SERVICES = {"postgres": POSTGRES_CONTAINER, "basic-memory": SERVER_CONTAINER}
POLL_SECONDS = 2.0


class PodmanInstalled:
    """Podman and a compose provider are on PATH."""

    name = "Podman"

    def __init__(self, runner: Runner) -> None:
        self.runner = runner

    def check(self) -> Status:
        """FAIL if Podman or compose is missing."""
        version = self.runner.run(["podman", "--version"])
        if not version.ok:
            return Status.fail("podman not found: install Podman (Podman Desktop on Windows or macOS) and run again")
        compose = self.runner.run(["podman", "compose", "version"])
        if not compose.ok:
            return Status.fail("`podman compose` does not work: install docker-compose or podman-compose")
        return Status.ok(version.stdout.strip())

    def apply(self) -> None:
        """Nothing to apply; check() fails instead."""


class Containers:
    """Both containers run with the configuration in compose.yml (compared by compose's config hash)."""

    name = "Containers"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def _compose(self, *args: str) -> list[str]:
        return ["podman", "compose", "-p", COMPOSE_PROJECT, "-f", str(self.settings.compose_file), *args]

    def _expected_hashes(self) -> dict[str, str] | None:
        result = self.runner.run(self._compose("config", "--hash=*"), cwd=self.settings.state_dir)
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
            return Status.change("podman compose up -d with a new compose.yml (creates or recreates the containers)")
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
        result = self.runner.run(self._compose("up", "-d"), cwd=self.settings.state_dir, timeout=1800)
        if not result.ok:
            raise StepError(f"podman compose up failed:\n{result.summary()}")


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
