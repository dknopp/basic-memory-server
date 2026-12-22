"""The host's own Basic Memory CLI must not share the container's Postgres.

The CLI on Windows or macOS sees the notes at a host path, while the server sees them at
/app/data/basic-memory. Two indexers writing different paths for the same project into one
database fight each other, so the CLI keeps its own SQLite index.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from bm_server.config import Settings
from bm_server.steps import Status

BACKEND_VARIABLE = "BASIC_MEMORY_DATABASE_BACKEND"
URL_VARIABLE = "BASIC_MEMORY_DATABASE_URL"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(frozen=True)
class LocalCliConfig:
    """Which database the host's Basic Memory CLI uses, and where that was set."""

    backend: str
    database_url: str | None
    source: str

    def points_at(self, pg_port: int) -> bool:
        """True if this is a Postgres backend on this machine's `pg_port`."""
        if self.backend != "postgres" or not self.database_url:
            return False
        try:
            address = urlsplit(self.database_url)
            port = address.port
        except ValueError:
            return False
        return address.hostname in LOCAL_HOSTS and port == pg_port


def read_local_cli_config(path: Path, environ: Mapping[str, str]) -> LocalCliConfig | None:
    """The CLI's database settings; environment variables win over config.json, as in Basic Memory."""
    stored: dict[str, Any] = {}
    source = str(path)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            loaded = {}
        stored = loaded if isinstance(loaded, dict) else {}
    if BACKEND_VARIABLE in environ or URL_VARIABLE in environ:
        source = f"{BACKEND_VARIABLE}/{URL_VARIABLE} in this environment"
    backend = environ.get(BACKEND_VARIABLE) or stored.get("database_backend")
    database_url = environ.get(URL_VARIABLE) or stored.get("database_url")
    if not backend and not path.exists():
        return None
    return LocalCliConfig(str(backend or "sqlite").lower(), database_url, source)


class LocalCli:
    """The host's Basic Memory CLI keeps its own SQLite index instead of the server's Postgres."""

    name = "Local Basic Memory CLI"

    def __init__(self, settings: Settings, environ: Mapping[str, str]) -> None:
        self.settings = settings
        self.environ = environ

    def check(self) -> Status:
        """WARN, with the fix, if the CLI points at the container's Postgres; never edits its config."""
        config = read_local_cli_config(self.settings.local_cli_config, self.environ)
        if config is None:
            return Status.ok("no local CLI config")
        if config.points_at(self.settings.pg_port):
            return Status.warn(
                f"the local CLI uses the server's Postgres (set in {config.source}). Its host paths would "
                f'fight the server\'s index: set "database_backend": "sqlite" and remove "database_url" there'
            )
        return Status.ok(f"{config.backend} index, separate from the server")

    def apply(self) -> None:
        """Nothing to apply: the CLI's config belongs to the user."""
