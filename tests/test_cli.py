"""Command line: step list per platform, argument parsing and exit codes."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import FakeRunner

from bm_server.cli import (
    EXIT_CHANGES_PENDING,
    EXIT_FAILED,
    EXIT_OK,
    build_steps,
    mode_from_args,
    parse_args,
    settings_from_args,
    summarize,
)
from bm_server.config import DEFAULT_MCP_PORT
from bm_server.platforms import NetworkMode, profile_for
from bm_server.steps import Mode, Status, StepResult


def names(steps: list) -> list[str]:
    return [step.name for step in steps]


def test_windows_includes_machine_steps(settings):
    step_names = names(build_steps(settings, FakeRunner(), profile_for("win32"), Mode.INSTALL))
    assert step_names[:3] == ["Podman", "Podman machine", "Machine memory"]
    assert step_names[-1] == "Search through MCP"
    assert step_names.index("Hook bridge") < step_names.index("BM_BIN for plugin hooks")
    assert "Server log errors" not in step_names
    assert "Shared folders" not in step_names
    assert "Machine starts at login" not in step_names


def test_macos_adds_shared_folders_and_login_agent(settings):
    step_names = names(build_steps(settings, FakeRunner(), profile_for("darwin"), Mode.INSTALL, user_id=501))
    assert step_names.index("Notes folder") < step_names.index("Shared folders") < step_names.index("compose.yml")
    assert step_names.index("Restart at boot") < step_names.index("Machine starts at login")
    assert step_names[-1] == "Search through MCP"


def test_linux_has_no_machine_steps_and_skip_claude(settings):
    step_names = names(build_steps(settings, FakeRunner(), profile_for("linux"), Mode.INSTALL, skip_claude=True))
    assert "Podman machine" not in step_names
    assert "Claude Code MCP server" not in step_names
    assert "BM_BIN for plugin hooks" not in step_names
    assert "Hook bridge" not in step_names
    assert "Local Basic Memory CLI" in step_names


def test_parse_args_defaults():
    args = parse_args([], profile_for("win32"))
    assert not args.check
    assert args.mcp_port == DEFAULT_MCP_PORT
    assert args.notes_dir == Path.home() / "basic-memory"
    assert args.machine_memory is None
    assert settings_from_args(args).network is NetworkMode.HOST


def test_network_defaults_by_platform_and_can_be_overridden():
    assert settings_from_args(parse_args([], profile_for("darwin"))).network is NetworkMode.PUBLISHED
    args = parse_args(["--network", "host"], profile_for("darwin"))
    assert settings_from_args(args).network is NetworkMode.HOST


DOCTOR_STEPS = ["Server log errors", "basic-memory doctor", "Hook bridge answers"]


def test_doctor_mode_adds_diagnostics_at_the_end(settings):
    step_names = names(build_steps(settings, FakeRunner(), profile_for("win32"), Mode.DOCTOR))
    assert step_names[-3:] == DOCTOR_STEPS
    skipped = names(build_steps(settings, FakeRunner(), profile_for("linux"), Mode.DOCTOR, skip_claude=True))
    assert skipped[-2:] == DOCTOR_STEPS[:2]


@pytest.mark.parametrize(("argv", "mode"), [([], Mode.INSTALL), (["--check"], Mode.CHECK), (["--doctor"], Mode.DOCTOR)])
def test_mode_from_args(argv, mode):
    assert mode_from_args(parse_args(argv, profile_for("win32"))) is mode


def test_check_and_doctor_are_exclusive(capsys):
    with pytest.raises(SystemExit):
        parse_args(["--check", "--doctor"], profile_for("win32"))
    assert "not allowed with" in capsys.readouterr().err


def test_state_dir_option_and_legacy_dir(tmp_path):
    settings = settings_from_args(parse_args(["--state-dir", str(tmp_path)], profile_for("win32")))
    assert settings.state_dir == tmp_path.resolve()
    assert settings.env_file == tmp_path.resolve() / ".env"
    assert settings.legacy_dir is not None


def test_exit_codes(capsys):
    ok = StepResult("a", Status.ok("x"))
    pending = StepResult("b", Status.change("y"))
    failed = StepResult("c", Status.fail("z"))
    assert summarize([ok], Mode.CHECK) == EXIT_OK
    assert summarize([ok, pending], Mode.CHECK) == EXIT_CHANGES_PENDING
    assert summarize([ok, pending], Mode.DOCTOR) == EXIT_CHANGES_PENDING
    assert summarize([ok, failed], Mode.INSTALL) == EXIT_FAILED
    assert summarize([ok, failed], Mode.DOCTOR) == EXIT_FAILED
    assert summarize([StepResult("b", Status.ok("y"), changed=True)], Mode.INSTALL) == EXIT_OK
    assert "1 change(s) made" in capsys.readouterr().out


def test_summary_counts_warnings(capsys):
    summarize([StepResult("a", Status.warn("careful"))], Mode.CHECK)
    assert "1 warning(s)" in capsys.readouterr().out
