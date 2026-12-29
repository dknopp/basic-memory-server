"""Claude Code steps: MCP registration and BM_BIN."""

from __future__ import annotations

import json

import pytest
from conftest import FakeRunner

from bm_server.claude import BmBinSetting, McpRegistration, registered_url
from bm_server.runner import CommandResult
from bm_server.steps import State

GET = ("claude", "mcp", "get", "basic-memory")


def test_registered_url():
    output = "basic-memory:\n  Scope: User config\n  Type: http\n  URL: http://127.0.0.1:8770/mcp\n"
    assert registered_url(output) == "http://127.0.0.1:8770/mcp"
    assert registered_url("nothing here") is None


def test_mcp_registration_ok(settings):
    runner = FakeRunner({GET: CommandResult(0, f"  URL: {settings.mcp_url}\n")})
    assert McpRegistration(runner, settings).check().state is State.OK


def test_mcp_registration_without_claude_warns(settings):
    runner = FakeRunner({GET: CommandResult(127, "", "not found")})
    assert McpRegistration(runner, settings).check().state is State.WARN


def test_mcp_registration_missing_is_added(settings):
    runner = FakeRunner({GET: CommandResult(1, "", "No MCP server found"), ("claude", "mcp", "add"): CommandResult(0)})
    step = McpRegistration(runner, settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("claude", "mcp", "add", "--transport", "http", "--scope", "user", "basic-memory")
    assert not runner.called("claude", "mcp", "remove")


def test_mcp_registration_wrong_url_is_replaced(settings):
    runner = FakeRunner(
        {
            GET: CommandResult(0, "  URL: http://127.0.0.1:1/mcp\n"),
            ("claude", "mcp", "remove"): CommandResult(0),
            ("claude", "mcp", "add"): CommandResult(0),
        }
    )
    step = McpRegistration(runner, settings)
    assert step.check().state is State.CHANGE
    step.apply()
    assert runner.called("claude", "mcp", "remove", "basic-memory", "--scope", "user")
    assert runner.called("claude", "mcp", "add")


@pytest.fixture
def with_uv(monkeypatch):
    monkeypatch.setattr("bm_server.claude.shutil.which", lambda name: f"/bin/{name}")


def test_bm_bin_is_set_keeping_other_settings(settings, with_uv):
    del with_uv
    settings.claude_dir.mkdir()
    original = {"env": {"OTHER": "1"}, "theme": "dark", "nested": {"émoji": "✓"}}
    settings.claude_settings_file.write_text(json.dumps(original, indent=2), encoding="utf-8")
    step = BmBinSetting(settings)
    assert step.check().state is State.CHANGE
    step.apply()
    updated = json.loads(settings.claude_settings_file.read_text(encoding="utf-8"))
    assert updated["env"] == {"OTHER": "1", "BM_BIN": settings.bm_bin}
    assert updated["theme"] == "dark"
    assert updated["nested"] == {"émoji": "✓"}
    backup = settings.claude_settings_file.with_name("settings.json.bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == original
    assert step.check().state is State.OK


def test_bm_bin_creates_missing_settings_file(settings, with_uv):
    del with_uv
    step = BmBinSetting(settings)
    step.apply()
    assert json.loads(settings.claude_settings_file.read_text(encoding="utf-8")) == {"env": {"BM_BIN": settings.bm_bin}}


def test_bm_bin_fails_on_invalid_settings(settings, with_uv):
    del with_uv
    settings.claude_dir.mkdir()
    settings.claude_settings_file.write_text("{broken", encoding="utf-8")
    assert BmBinSetting(settings).check().state is State.FAIL


@pytest.mark.parametrize("env", [None, ["BM_BIN"], "BM_BIN"])
def test_bm_bin_fails_when_env_is_not_an_object(settings, with_uv, env):
    del with_uv
    settings.claude_dir.mkdir()
    settings.claude_settings_file.write_text(json.dumps({"env": env}), encoding="utf-8")
    status = BmBinSetting(settings).check()
    assert status.state is State.FAIL
    assert f"env in {settings.claude_settings_file} is not a JSON object" in status.detail


def test_bm_bin_points_at_the_installed_bridge(settings):
    assert settings.bm_bin == f"uv run --quiet --script {settings.installed_bridge.as_posix()}"
    assert settings.installed_bridge.parent == settings.state_dir


def test_bm_bin_value_uses_forward_slashes(settings):
    assert "\\" not in settings.bm_bin
    assert settings.bm_bin.endswith("/bm_bridge.py")
