"""Installer settings and the file paths derived from them."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from bm_server.platforms import NetworkMode

# Folder holding pyproject.toml, bm_bridge.py and the generated files.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_PROJECT = "main"
DEFAULT_MCP_PORT = 8770
DEFAULT_PG_PORT = 5433
DEFAULT_IMAGE_TAG = "1.1.0"
RECOMMENDED_MACHINE_MEMORY_MIB = 4096

SERVER_CONTAINER = "basic-memory"
POSTGRES_CONTAINER = "basic-memory-postgres"
COMPOSE_PROJECT = "basic-memory-server"
MCP_SERVER_NAME = "basic-memory"


def default_claude_dir() -> Path:
    """Claude Code's config folder, as Claude Code resolves it."""
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(config_dir) if config_dir else Path.home() / ".claude"


@dataclass(frozen=True)
class Settings:
    """Everything the steps need to know about the target setup."""

    root: Path = PROJECT_ROOT
    notes_dir: Path = Path.home() / "basic-memory"
    claude_dir: Path = Path.home() / ".claude"
    project: str = DEFAULT_PROJECT
    mcp_port: int = DEFAULT_MCP_PORT
    pg_port: int = DEFAULT_PG_PORT
    image_tag: str = DEFAULT_IMAGE_TAG
    machine_memory_mib: int | None = None
    network: NetworkMode = NetworkMode.HOST
    launch_agents_dir: Path = Path.home() / "Library" / "LaunchAgents"
    ready_timeout_seconds: float = 180.0

    @property
    def env_file(self) -> Path:
        """The .env file holding the Postgres password."""
        return self.root / ".env"

    @property
    def compose_file(self) -> Path:
        """The rendered compose.yml."""
        return self.root / "compose.yml"

    @property
    def container_settings_file(self) -> Path:
        """Claude settings mounted into the container for the Basic Memory plugin's hooks."""
        return self.root / "claude-settings.json"

    @property
    def bridge_script(self) -> Path:
        """The BM_BIN bridge that runs plugin hook commands inside the container."""
        return self.root / "bm_bridge.py"

    @property
    def claude_settings_file(self) -> Path:
        """Claude Code's user settings.json."""
        return self.claude_dir / "settings.json"

    @property
    def mcp_url(self) -> str:
        """The streamable-HTTP MCP endpoint."""
        return f"http://127.0.0.1:{self.mcp_port}/mcp"

    @property
    def bm_bin(self) -> str:
        """The BM_BIN value Claude Code's hooks run."""
        return f"uv run --quiet --script {self.bridge_script.as_posix()}"
