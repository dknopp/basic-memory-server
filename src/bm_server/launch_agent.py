"""macOS: a launchd agent that starts the Podman machine at login, so the server comes back after a reboot."""

from __future__ import annotations

import plistlib
import shutil
from pathlib import Path, PurePosixPath

from bm_server.config import Settings
from bm_server.machine import find_machine
from bm_server.runner import Runner
from bm_server.steps import Status, StepError

AGENT_LABEL = "local.bm-server.podman-machine"


def agent_plist(podman_path: str, machine_name: str) -> bytes:
    """The launchd agent: run `podman machine start <name>` once at login."""
    return plistlib.dumps(
        {
            "Label": AGENT_LABEL,
            "ProgramArguments": [podman_path, "machine", "start", machine_name],
            "RunAtLoad": True,
            # podman finds its helpers (gvproxy, vfkit) through PATH; launchd's default PATH lacks Homebrew.
            "EnvironmentVariables": {"PATH": f"{PurePosixPath(podman_path).parent}:/usr/bin:/bin:/usr/sbin:/sbin"},
            "StandardOutPath": "/tmp/bm-server-podman-machine.log",  # noqa: S108 - launchd log, not a temp file
            "StandardErrorPath": "/tmp/bm-server-podman-machine.log",  # noqa: S108
        }
    )


class LoginAgent:
    """~/Library/LaunchAgents/local.bm-server.podman-machine.plist exists and is loaded."""

    name = "Machine starts at login"

    def __init__(self, runner: Runner, settings: Settings, user_id: int) -> None:
        self.runner = runner
        self.settings = settings
        self.user_id = user_id

    @property
    def plist_path(self) -> Path:
        """Where the agent is installed."""
        return self.settings.launch_agents_dir / f"{AGENT_LABEL}.plist"

    def _wanted(self) -> bytes | None:
        podman_path = shutil.which("podman")
        machine = find_machine(self.runner)
        if podman_path is None or machine is None:
            return None
        return agent_plist(podman_path, machine.name)

    def check(self) -> Status:
        """CHANGE if the agent is missing or different."""
        wanted = self._wanted()
        if wanted is None:
            return Status.fail("podman or its machine not found")
        if self.plist_path.exists() and self.plist_path.read_bytes() == wanted:
            return Status.ok(f"launchd agent {AGENT_LABEL}")
        return Status.change(f"install the launchd agent {self.plist_path}")

    def apply(self) -> None:
        """Write the agent and (re)load it into the user's launchd session."""
        wanted = self._wanted()
        if wanted is None:
            raise StepError("podman or its machine not found")
        self.plist_path.parent.mkdir(parents=True, exist_ok=True)
        self.plist_path.write_bytes(wanted)
        domain = f"gui/{self.user_id}"
        # bootout fails harmlessly when the agent was not loaded yet.
        self.runner.run(["launchctl", "bootout", f"{domain}/{AGENT_LABEL}"])
        result = self.runner.run(["launchctl", "bootstrap", domain, str(self.plist_path)])
        if not result.ok:
            raise StepError(f"launchctl bootstrap failed:\n{result.summary()}")
