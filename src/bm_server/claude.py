"""Steps that connect Claude Code: the MCP registration and BM_BIN for the Basic Memory plugin's hooks."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from bm_server.config import MCP_SERVER_NAME, Settings
from bm_server.files import backup
from bm_server.mcp_client import McpError, timed_search
from bm_server.runner import Runner
from bm_server.steps import Status, StepError


def registered_url(output: str) -> str | None:
    """The URL line of `claude mcp get`, if any."""
    for line in output.splitlines():
        key, _, value = line.strip().partition(":")
        if key.strip().lower() == "url":
            return value.strip()
    return None


class McpRegistration:
    """Claude Code lists the server, at user scope, under the configured URL."""

    name = "Claude Code MCP server"

    def __init__(self, runner: Runner, settings: Settings) -> None:
        self.runner = runner
        self.settings = settings

    def _current_url(self) -> tuple[bool, str | None]:
        """(claude CLI found, registered URL or None)."""
        result = self.runner.run(["claude", "mcp", "get", MCP_SERVER_NAME], timeout=60)
        if result.returncode == 127:  # noqa: PLR2004 - command not found
            return False, None
        return True, registered_url(result.stdout) if result.ok else None

    def check(self) -> Status:
        """WARN without the claude CLI; CHANGE if missing or pointing elsewhere."""
        found, url = self._current_url()
        if not found:
            return Status.warn(
                f"claude CLI not found; add the server yourself: "
                f"claude mcp add --transport http --scope user {MCP_SERVER_NAME} {self.settings.mcp_url}"
            )
        if url == self.settings.mcp_url:
            return Status.ok(f"{MCP_SERVER_NAME} -> {url}")
        if url:
            return Status.change(f"re-register {MCP_SERVER_NAME} from {url} to {self.settings.mcp_url}")
        return Status.change(f"register {MCP_SERVER_NAME} at {self.settings.mcp_url} (user scope)")

    def apply(self) -> None:
        """Remove any user-scope entry, then add the server."""
        found, url = self._current_url()
        if url:
            self.runner.run(["claude", "mcp", "remove", MCP_SERVER_NAME, "--scope", "user"], timeout=60)
        if not found:
            return
        result = self.runner.run(
            [
                "claude",
                "mcp",
                "add",
                "--transport",
                "http",
                "--scope",
                "user",
                MCP_SERVER_NAME,
                self.settings.mcp_url,
            ],
            timeout=60,
        )
        if not result.ok:
            raise StepError(f"claude mcp add failed: {result.output()}")


def load_claude_settings(path: Path) -> dict[str, Any]:
    """Claude Code's settings.json as a dict; empty if the file is missing."""
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise StepError(f"{path} is not valid JSON ({error}); fix it and run again") from error
    if not isinstance(loaded, dict):
        raise StepError(f"{path} is not a JSON object")
    return loaded


def configured_bm_bin(settings: Settings) -> str | None:
    """The BM_BIN value Claude Code's settings.json currently holds."""
    env = load_claude_settings(settings.claude_settings_file).get("env", {})
    value = env.get("BM_BIN") if isinstance(env, dict) else None
    return value if isinstance(value, str) and value else None


class BmBinSetting:
    """BM_BIN in Claude Code's settings.json points at bm_bridge.py, so plugin hooks run in the container."""

    name = "BM_BIN for plugin hooks"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _load(self) -> dict[str, Any]:
        return load_claude_settings(self.settings.claude_settings_file)

    def check(self) -> Status:
        """FAIL without uv; CHANGE if BM_BIN differs (the Hook bridge step installs the bridge itself)."""
        if shutil.which("uv") is None:
            return Status.fail("uv not found on PATH; the bridge runs with `uv run --script`")
        try:
            current = self._load().get("env", {}).get("BM_BIN")
        except StepError as error:
            return Status.fail(str(error))
        if current == self.settings.bm_bin:
            return Status.ok(f"BM_BIN set in {self.settings.claude_settings_file}")
        action = "change" if current else "set"
        return Status.change(f"{action} env.BM_BIN in {self.settings.claude_settings_file} (backup kept as .bak)")

    def apply(self) -> None:
        """Set env.BM_BIN, keeping every other setting."""
        path = self.settings.claude_settings_file
        current = self._load()
        env = current.setdefault("env", {})
        if not isinstance(env, dict):
            raise StepError(f"env in {path} is not a JSON object")
        env["BM_BIN"] = self.settings.bm_bin
        path.parent.mkdir(parents=True, exist_ok=True)
        backup(path)
        path.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


class SearchWorks:
    """A search through the MCP server succeeds; reports how long it took."""

    name = "Search through MCP"
    needs_running_server = True

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check(self) -> Status:
        """FAIL if the search errors."""
        try:
            first_ms, second_ms = timed_search(self.settings.mcp_url, self.settings.project)
        except McpError as error:
            return Status.fail(f"search failed: {error}")
        return Status.ok(f"bm_search in project {self.settings.project}: {first_ms:.0f} ms, then {second_ms:.0f} ms")

    def apply(self) -> None:
        """Nothing to apply."""
