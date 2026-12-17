"""macOS login agent."""

from __future__ import annotations

import plistlib
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import FakeRunner, machine_entry, machine_responses

from bm_server.config import Settings
from bm_server.launch_agent import AGENT_LABEL, LoginAgent, agent_plist
from bm_server.runner import CommandResult
from bm_server.steps import State, StepError

PODMAN = "/opt/homebrew/bin/podman"


@pytest.fixture
def macos_settings(settings: Settings, tmp_path: Path) -> Settings:
    return replace(settings, launch_agents_dir=tmp_path / "LaunchAgents")


@pytest.fixture(autouse=True)
def podman_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("bm_server.launch_agent.shutil.which", lambda name: PODMAN if name == "podman" else None)


def test_agent_plist_content() -> None:
    content = plistlib.loads(agent_plist(PODMAN, "podman-machine-default"))
    assert content["Label"] == AGENT_LABEL
    assert content["ProgramArguments"] == [PODMAN, "machine", "start", "podman-machine-default"]
    assert content["RunAtLoad"] is True
    assert content["EnvironmentVariables"]["PATH"].startswith("/opt/homebrew/bin:")


def agent_runner() -> FakeRunner:
    return FakeRunner({**machine_responses(machine_entry(), rootful=False), ("launchctl",): CommandResult(0)})


def test_login_agent_installs_and_loads(macos_settings: Settings) -> None:
    runner = agent_runner()
    step = LoginAgent(runner, macos_settings, user_id=501)
    assert step.check().state is State.CHANGE
    step.apply()
    assert plistlib.loads(step.plist_path.read_bytes())["ProgramArguments"][-1] == "m1"
    assert runner.called("launchctl", "bootstrap", "gui/501", str(step.plist_path))
    assert step.check().state is State.OK


def test_login_agent_rerun_changes_nothing(macos_settings: Settings) -> None:
    runner = agent_runner()
    LoginAgent(runner, macos_settings, user_id=501).apply()
    calls_before = len(runner.calls)
    assert LoginAgent(runner, macos_settings, user_id=501).check().state is State.OK
    assert not any(call[0] == "launchctl" for call in runner.calls[calls_before:])


def test_login_agent_bootstrap_failure(macos_settings: Settings) -> None:
    runner = FakeRunner(
        {
            **machine_responses(machine_entry(), rootful=False),
            ("launchctl", "bootout"): CommandResult(3, "", "not loaded"),
            ("launchctl", "bootstrap"): CommandResult(5, "", "Input/output error"),
        }
    )
    with pytest.raises(StepError, match="Input/output error"):
        LoginAgent(runner, macos_settings, user_id=501).apply()


def test_login_agent_without_machine_fails(macos_settings: Settings) -> None:
    assert LoginAgent(FakeRunner(machine_responses()), macos_settings, user_id=501).check().state is State.FAIL
