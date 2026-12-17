"""Command line: `bm-server` installs or updates the setup; `bm-server --check` only reports."""

from __future__ import annotations

import argparse
import os
import sys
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
)
from bm_server.files import ComposeFile, ContainerClaudeSettings, EnvFile, NotesDir
from bm_server.launch_agent import LoginAgent
from bm_server.machine_steps import MachineMemory, MachineRunning, RestartService, SharedFolders
from bm_server.platforms import NetworkMode, PlatformProfile, profile_for
from bm_server.podman import Containers, PodmanInstalled, ServerReady
from bm_server.runner import Runner, SubprocessRunner
from bm_server.steps import State, Step, StepResult, run_steps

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
    parser.add_argument("--check", action="store_true", help="report what would change; change nothing")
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


def settings_from_args(args: argparse.Namespace) -> Settings:
    """Build Settings from parsed arguments."""
    return Settings(
        root=PROJECT_ROOT,
        notes_dir=args.notes_dir.expanduser().resolve(),
        claude_dir=args.claude_dir.expanduser().resolve(),
        project=args.project,
        mcp_port=args.mcp_port,
        pg_port=args.pg_port,
        image_tag=args.image_tag,
        machine_memory_mib=args.machine_memory,
        network=NetworkMode.from_option(args.network),
    )


def build_steps(
    settings: Settings, runner: Runner, profile: PlatformProfile, skip_claude: bool, user_id: int = 0
) -> list[Step]:
    """The steps in dependency order, for this platform."""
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
        steps += [McpRegistration(runner, settings), BmBinSetting(settings)]
    steps.append(SearchWorks(settings))
    return steps


def print_result(result: StepResult) -> None:
    """One line per step, with the detail indented under it if it spans lines."""
    label = "done" if result.changed else LABELS[result.status.state]
    first, *rest = result.status.detail.splitlines() or [""]
    print(f"[{label}] {result.name}: {first}", flush=True)
    for line in rest:
        print(f"       {line}")


def summarize(results: list[StepResult], check_only: bool) -> int:
    """Print the closing line and return the exit code."""
    states = [result.status.state for result in results]
    if State.FAIL in states:
        print("\nStopped at the failed step; fix it and run again.")
        return EXIT_FAILED
    pending = states.count(State.CHANGE)
    if check_only and pending:
        print(f"\n{pending} step(s) would change. Run without --check to apply.")
        return EXIT_CHANGES_PENDING
    changed = sum(result.changed for result in results)
    print(f"\nAll set ({changed} change(s) made)." if not check_only else "\nEverything is in place.")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the installer."""
    profile = profile_for(sys.platform)
    args = parse_args(argv, profile)
    settings = settings_from_args(args)
    user_id = os.getuid() if hasattr(os, "getuid") else 0
    steps = build_steps(settings, SubprocessRunner(), profile, args.skip_claude, user_id)
    mode = "check" if args.check else "install"
    print(f"bm-server {mode} ({profile.system.value}, {settings.network.option} network): files in {settings.root}\n")
    results = run_steps(steps, apply_changes=not args.check, report=print_result)
    return summarize(results, args.check)
