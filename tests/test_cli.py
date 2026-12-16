"""Command line: step list per platform, argument parsing and exit codes."""

from __future__ import annotations

from pathlib import Path

from conftest import FakeRunner

from bm_server.cli import EXIT_CHANGES_PENDING, EXIT_FAILED, EXIT_OK, build_steps, parse_args, summarize
from bm_server.config import DEFAULT_MCP_PORT
from bm_server.steps import Status, StepResult


def names(steps):
    return [step.name for step in steps]


def test_windows_includes_machine_steps(settings):
    step_names = names(build_steps(settings, FakeRunner(), "win32", skip_claude=False))
    assert step_names[:3] == ["Podman", "Podman machine", "Machine memory"]
    assert step_names[-1] == "Search through MCP"
    assert "BM_BIN for plugin hooks" in step_names


def test_linux_has_no_machine_steps_and_skip_claude(settings):
    step_names = names(build_steps(settings, FakeRunner(), "linux", skip_claude=True))
    assert "Podman machine" not in step_names
    assert "Claude Code MCP server" not in step_names
    assert "BM_BIN for plugin hooks" not in step_names


def test_parse_args_defaults():
    args = parse_args([])
    assert not args.check
    assert args.mcp_port == DEFAULT_MCP_PORT
    assert args.notes_dir == Path.home() / "basic-memory"
    assert args.machine_memory is None


def test_exit_codes(capsys):
    ok = StepResult("a", Status.ok("x"))
    pending = StepResult("b", Status.change("y"))
    failed = StepResult("c", Status.fail("z"))
    assert summarize([ok], check_only=True) == EXIT_OK
    assert summarize([ok, pending], check_only=True) == EXIT_CHANGES_PENDING
    assert summarize([ok, failed], check_only=False) == EXIT_FAILED
    assert summarize([StepResult("b", Status.ok("y"), changed=True)], check_only=False) == EXIT_OK
    assert "1 change(s) made" in capsys.readouterr().out
