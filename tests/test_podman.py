"""Podman steps, driven by a fake runner."""

from __future__ import annotations

from dataclasses import replace

import pytest
from conftest import FakeRunner

from bm_server.config import Settings
from bm_server.files import render_compose
from bm_server.podman import Containers, PodmanInstalled, ServerReady
from bm_server.runner import CommandResult
from bm_server.steps import State, StepError

INSPECT_FORMAT = '{{.State.Status}} {{index .Config.Labels "com.docker.compose.config-hash"}}'


def test_podman_installed():
    runner = FakeRunner(
        {("podman", "--version"): CommandResult(0, "podman version 6\n"), ("podman", "compose"): CommandResult(0)}
    )
    assert PodmanInstalled(runner).check().state is State.OK
    assert PodmanInstalled(FakeRunner()).check().state is State.FAIL


def test_podman_without_compose_fails():
    runner = FakeRunner({("podman", "--version"): CommandResult(0, "podman version 6\n")})
    assert PodmanInstalled(runner).check().state is State.FAIL


def compose_runner(
    settings: Settings, server_hash: str = "h1", pg_hash: str = "h2", server_status: str = "running"
) -> FakeRunner:
    compose = ("podman", "compose", "-p", "basic-memory-server", "-f", str(settings.compose_file))
    inspect = ("podman", "inspect", "--format", INSPECT_FORMAT)
    return FakeRunner(
        {
            (*compose, "config"): CommandResult(0, "basic-memory h1\npostgres h2\n"),
            (*compose, "up"): CommandResult(0),
            (*inspect, "basic-memory"): CommandResult(0, f"{server_status} {server_hash}\n"),
            (*inspect, "basic-memory-postgres"): CommandResult(0, f"running {pg_hash}\n"),
        }
    )


def write_compose(settings: Settings) -> None:
    settings.compose_file.write_text(render_compose(settings), encoding="utf-8")


def test_containers_up_to_date(settings):
    write_compose(settings)
    assert Containers(compose_runner(settings), settings).check().state is State.OK


def test_containers_out_of_date_or_stopped(settings):
    write_compose(settings)
    assert Containers(compose_runner(settings, server_hash="old"), settings).check().state is State.CHANGE
    assert Containers(compose_runner(settings, server_status="exited"), settings).check().state is State.CHANGE


def test_containers_change_when_compose_file_differs(settings):
    settings.compose_file.write_text("old\n", encoding="utf-8")
    assert Containers(compose_runner(settings), settings).check().state is State.CHANGE


def test_containers_apply_runs_compose_up(settings):
    write_compose(settings)
    runner = compose_runner(settings)
    Containers(runner, settings).apply()
    assert runner.called("podman", "compose", "-p", "basic-memory-server", "-f", str(settings.compose_file), "up", "-d")


def test_server_ready_waits_for_postgres(settings, monkeypatch):
    monkeypatch.setattr("bm_server.podman.endpoint_answers", lambda url: True)
    unhealthy = FakeRunner({("podman", "inspect"): CommandResult(0, "starting\n")})
    assert ServerReady(unhealthy, settings).check().state is State.CHANGE
    healthy = FakeRunner({("podman", "inspect"): CommandResult(0, "healthy\n")})
    assert ServerReady(healthy, settings).check().state is State.OK


def test_server_ready_times_out(settings, monkeypatch):
    monkeypatch.setattr("bm_server.podman.endpoint_answers", lambda url: False)
    monkeypatch.setattr("bm_server.podman.POLL_SECONDS", 0)
    runner = FakeRunner({("podman", "inspect"): CommandResult(0, "healthy\n")})
    step = ServerReady(runner, replace(settings, ready_timeout_seconds=0))
    with pytest.raises(StepError, match="not answering"):
        step.apply()
