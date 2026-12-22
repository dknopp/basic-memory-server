"""The host's Basic Memory CLI must keep its own index, not the server's Postgres."""

from __future__ import annotations

import json

import pytest

from bm_server.local_cli import LocalCli, LocalCliConfig, read_local_cli_config
from bm_server.steps import State

SERVER_URL = "postgresql+asyncpg://basic_memory:secret@127.0.0.1:5433/basic_memory"


def write_config(settings, **values):
    settings.local_cli_config.write_text(json.dumps(values), encoding="utf-8")


def test_no_config_is_ok(settings):
    assert LocalCli(settings, {}).check().state is State.OK


def test_sqlite_config_is_ok(settings):
    write_config(settings, database_backend="sqlite", database_url=None)
    status = LocalCli(settings, {}).check()
    assert status.state is State.OK
    assert "sqlite" in status.detail


def test_config_pointing_at_the_server_postgres_warns(settings):
    write_config(settings, database_backend="postgres", database_url=SERVER_URL)
    status = LocalCli(settings, {}).check()
    assert status.state is State.WARN
    assert str(settings.local_cli_config) in status.detail
    assert "secret" not in status.detail


def test_environment_wins_over_the_config_file(settings):
    write_config(settings, database_backend="sqlite")
    environ = {"BASIC_MEMORY_DATABASE_BACKEND": "postgres", "BASIC_MEMORY_DATABASE_URL": SERVER_URL}
    status = LocalCli(settings, environ).check()
    assert status.state is State.WARN
    assert "environment" in status.detail


def test_environment_alone_is_read_without_a_config_file(settings):
    environ = {"BASIC_MEMORY_DATABASE_BACKEND": "postgres", "BASIC_MEMORY_DATABASE_URL": SERVER_URL}
    assert LocalCli(settings, environ).check().state is State.WARN


def test_malformed_config_is_treated_as_default(settings):
    settings.local_cli_config.write_text("{broken", encoding="utf-8")
    assert LocalCli(settings, {}).check().state is State.OK


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (SERVER_URL, True),
        ("postgresql://u:p@localhost:5433/db", True),
        ("postgresql://u:p@127.0.0.1:5432/db", False),
        ("postgresql://u:p@db.example.com:5433/db", False),
        ("postgresql://u:p@127.0.0.1:notaport/db", False),
        (None, False),
    ],
)
def test_points_at(url, expected):
    assert LocalCliConfig("postgres", url, "test").points_at(5433) is expected


def test_sqlite_never_points_at_postgres():
    assert not LocalCliConfig("sqlite", SERVER_URL, "test").points_at(5433)


def test_read_local_cli_config_returns_none_without_anything(tmp_path):
    assert read_local_cli_config(tmp_path / "missing.json", {}) is None
