"""Steps for the Podman machine VM (Windows, macOS) and the restart service on every platform."""

from __future__ import annotations

from bm_server.config import RECOMMENDED_MACHINE_MEMORY_MIB, Settings
from bm_server.machine import Machine, find_machine, machine_sees, run_in_machine
from bm_server.platforms import NetworkMode, PlatformProfile
from bm_server.runner import CommandResult, Runner
from bm_server.steps import Status, StepError

RESTART_SERVICE = "podman-restart.service"
NO_MACHINE = "no Podman machine: run `podman machine init --now` (add --rootful on Windows), then run again"


def _require_machine(runner: Runner) -> Machine:
    machine = find_machine(runner)
    if machine is None:
        raise StepError(NO_MACHINE)
    return machine


class MachineRunning:
    """The Podman machine exists and is running; host networking also wants it rootful."""

    name = "Podman machine"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def check(self) -> Status:
        """CHANGE if the machine is stopped; FAIL if there is none."""
        machine = find_machine(self.runner)
        if machine is None:
            return Status.fail(NO_MACHINE)
        if not machine.running:
            return Status.change(f"start {machine.name}")
        mode = "rootful" if machine.rootful else "rootless"
        if not machine.rootful and self.settings.network is NetworkMode.HOST:
            return Status.warn(f"{machine.name} is running rootless; host networking was tested rootful")
        return Status.ok(f"{machine.name} running ({mode})")

    def apply(self) -> None:
        """Start the machine."""
        machine = _require_machine(self.runner)
        result = self.runner.run(["podman", "machine", "start", machine.name], timeout=300)
        if not result.ok:
            raise StepError(f"podman machine start failed:\n{result.summary()}")


class MachineMemory:
    """The machine's memory: changed only when --machine-memory is given, otherwise a warning if low."""

    name = "Machine memory"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def check(self) -> Status:
        """CHANGE if --machine-memory differs from the machine; WARN below the recommended size."""
        machine = find_machine(self.runner)
        if machine is None:
            return Status.fail(NO_MACHINE)
        wanted = self.settings.machine_memory_mib
        if wanted is not None and wanted != machine.memory_mib:
            return Status.change(
                f"set {machine.name} from {machine.memory_mib} to {wanted} MiB "
                "(stops the machine and its containers briefly)"
            )
        if machine.memory_mib < RECOMMENDED_MACHINE_MEMORY_MIB:
            return Status.warn(
                f"{machine.memory_mib} MiB; use --machine-memory {RECOMMENDED_MACHINE_MEMORY_MIB} "
                "if other containers (such as MongoDB) share the machine"
            )
        return Status.ok(f"{machine.memory_mib} MiB")

    def apply(self) -> None:
        """Stop the machine, set its memory, and start it again."""
        name = _require_machine(self.runner).name
        for args in (
            ["podman", "machine", "stop", name],
            ["podman", "machine", "set", "--memory", str(self.settings.machine_memory_mib), name],
            ["podman", "machine", "start", name],
        ):
            result = self.runner.run(args, timeout=300)
            if not result.ok:
                raise StepError(f"{' '.join(args)} failed:\n{result.summary()}")


class SharedFolders:
    """The folders compose bind-mounts are visible inside the machine (macOS shares only $HOME by default)."""

    name = "Shared folders"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def check(self) -> Status:
        """FAIL, with the fix, if a folder is outside the machine's shared folders."""
        machine = find_machine(self.runner)
        if machine is None:
            return Status.fail(NO_MACHINE)
        folders = [self.settings.notes_dir, self.settings.claude_dir / "projects", self.settings.state_dir]
        missing = [folder for folder in folders if not machine_sees(self.runner, machine, folder)]
        if missing:
            listed = ", ".join(str(folder) for folder in missing)
            return Status.fail(
                f"not visible inside {machine.name}: {listed}. Move them under your home folder, or re-create "
                f"the machine sharing them: podman machine init -v $HOME:$HOME -v <folder>:<folder>"
            )
        return Status.ok(f"{len(folders)} folders visible inside {machine.name}")

    def apply(self) -> None:
        """Nothing to apply; the machine's shares are fixed when it is created."""


class RestartService:
    """podman-restart.service is enabled, so restart=always containers come back after a reboot.

    Rootful machines use the system service. Rootless machines (macOS) and Linux hosts use the
    user's service, which also needs lingering so it starts without a login session.
    """

    name = "Restart at boot"

    def __init__(self, runner: Runner, profile: PlatformProfile) -> None:
        self.runner = runner
        self.profile = profile

    def _target(self) -> Machine | None:
        return _require_machine(self.runner) if self.profile.uses_machine else None

    def _run(self, machine: Machine | None, command: list[str]) -> CommandResult:
        if machine is None:
            return self.runner.run(command)
        return run_in_machine(self.runner, machine.ssh(*command))

    @staticmethod
    def _systemctl(machine: Machine | None, *args: str) -> list[str]:
        user_scope = machine is None or not machine.rootful
        return ["systemctl", *(["--user"] if user_scope else []), *args]

    @staticmethod
    def _needs_linger(machine: Machine | None) -> bool:
        return machine is None or not machine.rootful

    def _lingers(self, machine: Machine | None) -> bool:
        user = machine.ssh_user if machine else ""
        result = self._run(machine, ["loginctl", "show-user", *([user] if user else []), "--property=Linger"])
        return result.stdout.strip() == "Linger=yes"

    def check(self) -> Status:
        """CHANGE if the service, or lingering where it is needed, is not enabled."""
        try:
            machine = self._target()
        except StepError as error:
            return Status.fail(str(error))
        enabled = self._run(machine, self._systemctl(machine, "is-enabled", RESTART_SERVICE))
        if enabled.stdout.strip() != "enabled":
            return Status.change(f"enable {RESTART_SERVICE}")
        if self._needs_linger(machine) and not self._lingers(machine):
            return Status.change("enable lingering, so the user service starts at boot without a login")
        where = f"in {machine.name}" if machine else "for this user"
        scope = "" if machine and machine.rootful else " (user service, lingering)"
        return Status.ok(f"{RESTART_SERVICE} enabled {where}{scope}")

    def apply(self) -> None:
        """Enable the service and, for a user service, lingering."""
        machine = self._target()
        commands = [self._systemctl(machine, "enable", RESTART_SERVICE)]
        if self._needs_linger(machine):
            user = machine.ssh_user if machine else ""
            commands.append(["sudo", "loginctl", "enable-linger", user] if user else ["loginctl", "enable-linger"])
        for command in commands:
            result = self._run(machine, command)
            if not result.ok:
                raise StepError(f"{' '.join(command)} failed:\n{result.summary()}")
