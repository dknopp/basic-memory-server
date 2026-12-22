"""File steps: notes folder, .env password, compose.yml, container Claude settings."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from bm_server.config import Settings
from bm_server.files import (
    BridgeScript,
    ComposeFile,
    ContainerClaudeSettings,
    EnvFile,
    NotesDir,
    packaged_bridge,
    read_env_file,
    render_compose,
)
from bm_server.platforms import NetworkMode
from bm_server.steps import State

MIN_PASSWORD_LENGTH = 24


def test_render_compose_fills_every_placeholder(settings):
    rendered = render_compose(settings)
    assert "@" + "NOTES_DIR" not in rendered
    assert not any(line for line in rendered.splitlines() if "@" in line and "@127.0.0.1" not in line)
    assert f"{settings.notes_dir.as_posix()}:/app/data/basic-memory:rw" in rendered
    assert f"{(settings.claude_dir / 'projects').as_posix()}:/claude/projects:ro" in rendered
    assert f"{settings.container_settings_file.as_posix()}:/home/appuser/.claude/settings.json:ro" in rendered
    assert '"--port", "8770"' in rendered
    assert "pg_isready -p 5433" in rendered
    assert "basic-memory:1.1.0" in rendered
    assert "${POSTGRES_PASSWORD}" in rendered


def test_render_compose_uses_custom_ports_and_tag(settings):
    rendered = render_compose(replace(settings, mcp_port=9000, pg_port=6000, image_tag="9.9.9", project="work"))
    assert '"--port", "9000"' in rendered
    assert "127.0.0.1:6000/basic_memory" in rendered
    assert "basic-memory:9.9.9" in rendered
    assert "BASIC_MEMORY_DEFAULT_PROJECT: work" in rendered


def test_notes_dir_is_created(settings):
    step = NotesDir(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert step.check().state is State.OK


def test_notes_dir_that_is_a_file_fails(settings):
    settings.notes_dir.write_text("", encoding="utf-8")
    assert NotesDir(settings).check().state is State.FAIL


def test_env_file_generates_a_password(settings):
    step = EnvFile(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    password = read_env_file(settings.env_file)["POSTGRES_PASSWORD"]
    assert len(password) >= MIN_PASSWORD_LENGTH
    assert step.check().state is State.OK


def test_env_file_keeps_other_lines_and_an_existing_password(settings):
    settings.env_file.write_text("OTHER=1", encoding="utf-8")
    EnvFile(settings).apply()
    values = read_env_file(settings.env_file)
    assert values["OTHER"] == "1"
    first = values["POSTGRES_PASSWORD"]
    assert EnvFile(settings).check().state is State.OK
    assert read_env_file(settings.env_file)["POSTGRES_PASSWORD"] == first


@pytest.fixture(name="legacy_settings")
def fixture_legacy_settings(settings, tmp_path):
    """Settings with an older install's .env in the checkout."""
    legacy_dir = tmp_path / "checkout"
    legacy_dir.mkdir()
    (legacy_dir / ".env").write_text("POSTGRES_PASSWORD=from-older-install\n", encoding="utf-8")
    return replace(settings, legacy_dir=legacy_dir)


def test_env_file_carries_over_the_older_password(legacy_settings):
    step = EnvFile(legacy_settings)
    status = step.check()
    assert status.state is State.CHANGE
    assert "copy the existing password" in status.detail
    step.apply()
    assert read_env_file(legacy_settings.env_file)["POSTGRES_PASSWORD"] == "from-older-install"
    after = step.check()
    assert after.state is State.OK
    assert "can be deleted" in after.detail


def test_env_file_prefers_the_state_password_over_the_older_one(legacy_settings):
    legacy_settings.env_file.write_text("POSTGRES_PASSWORD=current\n", encoding="utf-8")
    step = EnvFile(legacy_settings)
    assert step.check().state is State.OK
    assert read_env_file(legacy_settings.env_file)["POSTGRES_PASSWORD"] == "current"


def test_env_file_ignores_legacy_dir_equal_to_state_dir(settings):
    same = replace(settings, legacy_dir=settings.state_dir)
    assert "generate" in EnvFile(same).check().detail


def test_env_file_creates_a_missing_state_dir(settings, tmp_path):
    fresh = replace(settings, state_dir=tmp_path / "new" / "state")
    EnvFile(fresh).apply()
    assert read_env_file(fresh.env_file)["POSTGRES_PASSWORD"]


def test_bridge_script_installs_then_is_up_to_date(settings):
    step = BridgeScript(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert settings.installed_bridge.read_text(encoding="utf-8") == packaged_bridge()
    assert step.check().state is State.OK


def test_bridge_script_replaces_a_different_copy_keeping_a_backup(settings):
    settings.installed_bridge.write_text("# old bridge\n", encoding="utf-8")
    step = BridgeScript(settings)
    assert "update" in step.check().detail
    step.apply()
    backup_path = settings.installed_bridge.with_name("bm_bridge.py.bak")
    assert backup_path.read_text(encoding="utf-8") == "# old bridge\n"
    assert step.check().state is State.OK


def test_packaged_bridge_is_a_standalone_uv_script():
    assert packaged_bridge().startswith("#!/usr/bin/env -S uv run --quiet --script")


def test_read_env_file_ignores_comments_and_quotes(tmp_path: Path):
    path = tmp_path / ".env"
    path.write_text("# comment\n\nKEY='value'\nBROKEN\n", encoding="utf-8")
    assert read_env_file(path) == {"KEY": "value"}


def test_compose_file_written_then_up_to_date(settings):
    step = ComposeFile(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert step.check().state is State.OK
    assert not settings.compose_file.with_name("compose.yml.bak").exists()


def test_compose_file_edit_is_backed_up(settings):
    settings.compose_file.write_text("hand edited\n", encoding="utf-8")
    step = ComposeFile(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert settings.compose_file.with_name("compose.yml.bak").read_text(encoding="utf-8") == "hand edited\n"
    assert step.check().state is State.OK


def test_container_claude_settings(settings):
    step = ContainerClaudeSettings(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert json.loads(settings.container_settings_file.read_text(encoding="utf-8")) == {
        "basicMemory": {"primaryProject": "main"}
    }
    assert step.check().state is State.OK


def test_container_claude_settings_invalid_json_is_rewritten(settings):
    settings.container_settings_file.write_text("{not json", encoding="utf-8")
    step = ContainerClaudeSettings(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert step.check().state is State.OK


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.skipif(os.name != "nt", reason="the golden file uses Windows paths")
def test_host_render_matches_the_windows_golden_file():
    windows = Settings(
        state_dir=Path("C:/Users/someone/.bm-server"),
        notes_dir=Path("C:/Users/someone/basic-memory"),
        claude_dir=Path("C:/Users/someone/.claude"),
    )
    expected = (FIXTURES / "compose.host.windows.yml").read_text(encoding="utf-8")
    assert render_compose(windows) == expected


def test_published_render_uses_ports_and_service_names(settings):
    rendered = render_compose(replace(settings, network=NetworkMode.PUBLISHED, mcp_port=9000, pg_port=6000))
    assert "network_mode" not in rendered
    assert '"127.0.0.1:9000:9000"' in rendered
    assert '"127.0.0.1:6000:5432"' in rendered
    assert '"--host", "0.0.0.0", "--port", "9000"' in rendered
    assert "@postgres:5432/basic_memory" in rendered
    assert "@127.0.0.1" not in rendered
    published = [line for line in rendered.splitlines() if line.strip().startswith('- "') and ":" in line]
    assert all('"127.0.0.1:' in line for line in published)
    assert f"{settings.notes_dir.as_posix()}:/app/data/basic-memory:rw" in rendered
    assert "@" + "PROJECT@" not in rendered


def test_host_and_published_templates_mount_the_same_volumes(settings):
    def mounts(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines() if line.strip().startswith("- ") and ":/" in line]

    host = render_compose(settings)
    published = render_compose(replace(settings, network=NetworkMode.PUBLISHED))
    assert mounts(host) == mounts(published)
