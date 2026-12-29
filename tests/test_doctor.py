"""Doctor diagnostics: container logs, basic-memory doctor, the hook bridge."""

from __future__ import annotations

import json

from conftest import FakeRunner

from bm_server.doctor import BridgeAnswers, ContainerDoctor, ContainerLogs
from bm_server.runner import CommandResult
from bm_server.steps import State

LOGS = ("podman", "logs")
DOCTOR = ("podman", "exec", "basic-memory", "basic-memory", "doctor")
BRIDGE = ("uv", "run", "--quiet", "--script")


def test_clean_logs_are_ok():
    runner = FakeRunner({LOGS: CommandResult(0, 'INFO: "POST /mcp HTTP/1.1" 200 OK\n')})
    assert ContainerLogs(runner).check().state is State.OK


def test_log_errors_warn_with_the_latest():
    lines = "INFO: fine\nERROR: first problem\nINFO: fine\nTraceback (most recent call last):\n"
    status = ContainerLogs(FakeRunner({LOGS: CommandResult(0, "", lines)})).check()
    assert status.state is State.WARN
    assert "2 error line(s)" in status.detail
    assert "Traceback" in status.detail


def test_unreadable_logs_warn():
    assert ContainerLogs(FakeRunner()).check().state is State.WARN


def test_container_doctor_passes_and_reports_problems():
    passed = FakeRunner({DOCTOR: CommandResult(0, "Doctor checks passed.\n")})
    assert ContainerDoctor(passed).check().detail == "Doctor checks passed."
    failed = FakeRunner({DOCTOR: CommandResult(1, "project main: 3 files not indexed\n")})
    status = ContainerDoctor(failed).check()
    assert status.state is State.WARN
    assert "not indexed" in status.detail


def set_bm_bin(settings, value):
    settings.claude_dir.mkdir(exist_ok=True)
    settings.claude_settings_file.write_text(json.dumps({"env": {"BM_BIN": value}}), encoding="utf-8")


def test_bridge_answers_with_the_version(settings):
    set_bm_bin(settings, settings.bm_bin)
    runner = FakeRunner({BRIDGE: CommandResult(0, "Basic Memory version: 1.1.0\n")})
    status = BridgeAnswers(runner, settings).check()
    assert status.state is State.OK
    assert runner.calls[0][-2:] == [settings.installed_bridge.as_posix(), "--version"]


def test_bridge_failure_fails(settings):
    set_bm_bin(settings, settings.bm_bin)
    runner = FakeRunner({BRIDGE: CommandResult(1, "", "Error: no such container: basic-memory")})
    status = BridgeAnswers(runner, settings).check()
    assert status.state is State.FAIL
    assert "no such container" in status.detail


def test_bridge_with_an_unclosed_quote_fails(settings):
    set_bm_bin(settings, 'uv "run')
    status = BridgeAnswers(FakeRunner(), settings).check()
    assert status.state is State.FAIL
    assert 'uv "run' in status.detail


def test_bridge_without_bm_bin_fails(settings):
    status = BridgeAnswers(FakeRunner(), settings).check()
    assert status.state is State.FAIL
    assert "not set" in status.detail


def test_bridge_with_broken_settings_fails(settings):
    settings.claude_dir.mkdir()
    settings.claude_settings_file.write_text("{broken", encoding="utf-8")
    assert BridgeAnswers(FakeRunner(), settings).check().state is State.FAIL
