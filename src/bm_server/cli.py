"""Command line: `bm-server` installs or updates the setup; `--check` and `--doctor` only report."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from bm_server.claude import BmBinSetting, McpRegistration, SearchWorks
from bm_server.config import (
    DEFAULT_IMAGE_TAG,
    DEFAULT_MCP_PORT,
    DEFAULT_PG_PORT,
    DEFAULT_PROJECT,
    PROJECT_ROOT,
    Settings,
    default_claude_dir,
    default_state_dir,
)
from bm_server.doctor import BridgeAnswers, ContainerDoctor, ContainerLogs
from bm_server.files import BridgeScript, ComposeFile, ContainerClaudeSettings, EnvFile, NotesDir
from bm_server.launch_agent import LoginAgent
from bm_server.local_cli import LocalCli
from bm_server.machine_steps import MachineMemory, MachineRunning, RestartService, SharedFolders
from bm_server.platforms import NetworkMode, PlatformProfile, profile_for
from bm_server.podman import Containers, PodmanInstalled, ServerReady
from bm_server.runner import Runner, SubprocessRunner
from bm_server.steps import Mode, State, Step, StepResult, run_steps

EXIT_OK = 0
EXIT_CHANGES_PENDING = 1
EXIT_FAILED = 2

LABELS = {State.OK: " ok ", State.CHANGE: "todo", State.WARN: "warn", State.FAIL: "FAIL", State.SKIP: "skip"}


def parse_args(argv: list[str] | None, profile: PlatformProfile) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(
        prog="bm-server",
        description="Install Basic Memory as a shared MCP server on Podman with Postgres + pgvector, "
        "and connect Claude Code to it. Safe to run again: it changes only what is missing or different.",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="report what would change; change nothing")
    modes.add_argument(
        "--doctor", action="store_true", help="--check plus diagnostics: logs, basic-memory doctor, the hook bridge"
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=default_state_dir(),
        help="where .env, compose.yml and the hook bridge live (default: $BM_SERVER_HOME or ~/.bm-server)",
    )
    parser.add_argument("--notes-dir", type=Path, default=Path.home() / "basic-memory", help="notes folder")
    parser.add_argument("--claude-dir", type=Path, default=default_claude_dir(), help="Claude Code config folder")
    parser.add_argument("--project", default=DEFAULT_PROJECT, help="Basic Memory project name")
    parser.add_argument("--mcp-port", type=int, default=DEFAULT_MCP_PORT)
    parser.add_argument("--pg-port", type=int, default=DEFAULT_PG_PORT)
    parser.add_argument("--image-tag", default=DEFAULT_IMAGE_TAG, help="basic-memory image tag")
    parser.add_argument(
        "--machine-memory", type=int, metavar="MIB", help="set the Podman machine's memory (restarts it)"
    )
    parser.add_argument(
        "--network",
        choices=[mode.option for mode in NetworkMode],
        default=profile.default_network.option,
        help="host: containers use the (VM's) host network; published: ports published on 127.0.0.1 "
        f"(default here: {profile.default_network.option})",
    )
    parser.add_argument("--skip-claude", action="store_true", help="leave Claude Code's configuration alone")
    return parser.parse_args(argv)


def mode_from_args(args: argparse.Namespace) -> Mode:
    """The run mode chosen on the command line."""
    if args.doctor:
        return Mode.DOCTOR
    return Mode.CHECK if args.check else Mode.INSTALL


def settings_from_args(args: argparse.Namespace) -> Settings:
    """Build Settings from parsed arguments."""
    return Settings(
        state_dir=args.state_dir.expanduser().resolve(),
        legacy_dir=PROJECT_ROOT,
        notes_dir=args.notes_dir.expanduser().resolve(),
        claude_dir=args.claude_dir.expanduser().resolve(),
        project=args.project,
        mcp_port=args.mcp_port,
        pg_port=args.pg_port,
        image_tag=args.image_tag,
        machine_memory_mib=args.machine_memory,
        network=NetworkMode.from_option(args.network),
    )


def build_steps(  # noqa: PLR0913 - the composition root wires every dependency here
    settings: Settings,
    runner: Runner,
    profile: PlatformProfile,
    mode: Mode,
    *,
    skip_claude: bool = False,
    environ: Mapping[str, str] | None = None,
    user_id: int = 0,
) -> list[Step]:
    """The steps in dependency order, for this platform and mode."""
    steps: list[Step] = [PodmanInstalled(runner)]
    if profile.uses_machine:
        steps += [MachineRunning(runner, settings), MachineMemory(runner, settings)]
    steps.append(NotesDir(settings))
    if profile.checks_shared_folders:
        steps.append(SharedFolders(runner, settings))
    steps += [
        EnvFile(settings),
        ComposeFile(settings),
        ContainerClaudeSettings(settings),
        Containers(runner, settings),
        ServerReady(runner, settings),
        RestartService(runner, profile),
    ]
    if profile.needs_login_agent:
        steps.append(LoginAgent(runner, settings, user_id))
    if not skip_claude:
        steps += [McpRegistration(runner, settings), BridgeScript(settings), BmBinSetting(settings)]
    steps += [LocalCli(settings, environ or {}), SearchWorks(settings)]
    if mode is Mode.DOCTOR:
        steps += [ContainerLogs(runner), ContainerDoctor(runner)]
        if not skip_claude:
            steps.append(BridgeAnswers(runner, settings))
    return steps


def print_result(result: StepResult) -> None:
    """One line per step, with the detail indented under it if it spans lines."""
    label = "done" if result.changed else LABELS[result.status.state]
    first, *rest = result.status.detail.splitlines() or [""]
    print(f"[{label}] {result.name}: {first}", flush=True)
    for line in rest:
        print(f"       {line}")


def summarize(results: list[StepResult], mode: Mode) -> int:
    """Print the closing line and return the exit code."""
    states = [result.status.state for result in results]
    warnings = states.count(State.WARN)
    note = f" {warnings} warning(s) above." if warnings else ""
    if State.FAIL in states:
        if mode.stops_on_failure:
            print("\nStopped at the failed step; fix it and run again.")
        else:
            print(f"\n{states.count(State.FAIL)} step(s) failed.{note}")
        return EXIT_FAILED
    pending = states.count(State.CHANGE)
    if not mode.applies_changes and pending:
        print(f"\n{pending} step(s) would change. Run without --{mode.value} to apply.{note}")
        return EXIT_CHANGES_PENDING
    if mode.applies_changes:
        changed = sum(result.changed for result in results)
        print(f"\nAll set ({changed} change(s) made).{note}")
    else:
        print(f"\nEverything is in place.{note}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the installer."""
    profile = profile_for(sys.platform)
    args = parse_args(argv, profile)
    settings = settings_from_args(args)
    mode = mode_from_args(args)
    user_id = os.getuid() if hasattr(os, "getuid") else 0
    steps = build_steps(
        settings, SubprocessRunner(), profile, mode, skip_claude=args.skip_claude, environ=os.environ, user_id=user_id
    )
    system, network = profile.system.value, settings.network.option
    print(f"bm-server {mode.value} ({system}, {network} network): files in {settings.state_dir}\n")
    results = run_steps(steps, mode, report=print_result)
    return summarize(results, mode)
