"""The Claude Code plugin files: manifests and skills."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[1]
SKILLS = REPOSITORY / "skills"
INJECTED_COMMAND = re.compile(r"!`([^`]+)`")
INSTALLER = 'uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server'


def manifest(name: str) -> dict:
    return json.loads((REPOSITORY / ".claude-plugin" / name).read_text(encoding="utf-8"))


def frontmatter(skill: str) -> tuple[dict[str, str], str]:
    text = (SKILLS / skill / "SKILL.md").read_text(encoding="utf-8")
    _, header, body = text.split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
    return fields, body


def test_plugin_manifest_matches_the_package_version():
    plugin = manifest("plugin.json")
    project = tomllib.loads((REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert plugin["name"] == "bm-server"
    assert plugin["version"] == project["version"]
    assert plugin["description"]
    assert plugin["author"]["name"]


def test_marketplace_lists_this_plugin_and_allows_its_dependency():
    marketplace = manifest("marketplace.json")
    assert marketplace["owner"]["name"]
    assert [entry["source"] for entry in marketplace["plugins"]] == ["./"]
    dependency_marketplaces = {entry["marketplace"] for entry in manifest("plugin.json")["dependencies"]}
    assert dependency_marketplaces <= set(marketplace["allowCrossMarketplaceDependenciesOn"])


@pytest.mark.parametrize("skill", ["setup", "check", "doctor"])
def test_skill_runs_the_installer_from_the_plugin(skill):
    fields, body = frontmatter(skill)
    assert fields["description"]
    assert INSTALLER in fields["allowed-tools"]
    commands = INJECTED_COMMAND.findall(body)
    assert commands
    assert all(command.startswith(INSTALLER) for command in commands)


@pytest.mark.parametrize(("skill", "mode"), [("setup", "--check"), ("check", "--check"), ("doctor", "--doctor")])
def test_injected_commands_only_report(skill, mode):
    _, body = frontmatter(skill)
    assert all(f"bm-server {mode} " in command for command in INJECTED_COMMAND.findall(body))


def test_only_setup_is_kept_from_the_model():
    assert frontmatter("setup")[0].get("disable-model-invocation") == "true"
    assert "disable-model-invocation" not in frontmatter("check")[0]
    assert "disable-model-invocation" not in frontmatter("doctor")[0]


def test_license_is_declared_the_same_everywhere():
    project = tomllib.loads((REPOSITORY / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == manifest("plugin.json")["license"] == "AGPL-3.0-only"
    assert "GNU AFFERO GENERAL PUBLIC LICENSE" in (REPOSITORY / "LICENSE").read_text(encoding="utf-8")
