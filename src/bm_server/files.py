"""Steps that write files: notes folder, .env, compose.yml, the container's Claude settings and the bridge."""

from __future__ import annotations

import json
import secrets
import shutil
from importlib import resources
from pathlib import Path

from bm_server.config import Settings
from bm_server.steps import Status, StepError

PASSWORD_KEY = "POSTGRES_PASSWORD"


def backup(path: Path) -> Path | None:
    """Copy `path` to `<name>.bak` before it is overwritten; return the backup's path."""
    if not path.exists():
        return None
    backup_path = path.with_name(path.name + ".bak")
    shutil.copy2(path, backup_path)
    return backup_path


def read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines, ignoring blanks and comments."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def render_compose(settings: Settings) -> str:
    """Fill the compose template with this machine's paths and ports."""
    template = resources.files("bm_server").joinpath("templates", settings.network.value).read_text(encoding="utf-8")
    replacements = {
        "@NOTES_DIR_DISPLAY@": str(settings.notes_dir),
        "@NOTES_DIR@": settings.notes_dir.as_posix(),
        "@CONTAINER_SETTINGS@": settings.container_settings_file.as_posix(),
        "@CLAUDE_PROJECTS_DIR@": (settings.claude_dir / "projects").as_posix(),
        "@MCP_PORT@": str(settings.mcp_port),
        "@PG_PORT@": str(settings.pg_port),
        "@IMAGE_TAG@": settings.image_tag,
        "@PROJECT@": settings.project,
    }
    for placeholder, value in replacements.items():
        template = template.replace(placeholder, value)
    return template


def container_settings_json(settings: Settings) -> str:
    """The Claude settings the Basic Memory plugin's hooks read inside the container."""
    return json.dumps({"basicMemory": {"primaryProject": settings.project}}, indent=2) + "\n"


def _replace_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup(path)
    path.write_text(content, encoding="utf-8", newline="\n")


class NotesDir:
    """The notes folder that is mounted into the container."""

    name = "Notes folder"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check(self) -> Status:
        """OK if the folder exists."""
        path = self.settings.notes_dir
        if path.is_dir():
            return Status.ok(str(path))
        if path.exists():
            return Status.fail(f"{path} exists but is not a folder")
        return Status.change(f"create {path}")

    def apply(self) -> None:
        """Create the folder."""
        self.settings.notes_dir.mkdir(parents=True, exist_ok=True)


class EnvFile:
    """The .env file with the Postgres password.

    An existing password is never replaced: the database volume keeps the password it was created
    with. Versions before 0.2 kept .env in the checkout (`legacy_dir`), so that password is carried over.
    """

    name = "Postgres password"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _legacy_env(self) -> Path | None:
        legacy_dir = self.settings.legacy_dir
        if legacy_dir is None or legacy_dir.resolve() == self.settings.state_dir.resolve():
            return None
        legacy_env = legacy_dir / ".env"
        return legacy_env if read_env_file(legacy_env).get(PASSWORD_KEY) else None

    def check(self) -> Status:
        """OK if .env has a password; CHANGE to carry one over, or to generate one."""
        if read_env_file(self.settings.env_file).get(PASSWORD_KEY):
            legacy_env = self._legacy_env()
            leftover = f"; {legacy_env} is no longer read and can be deleted" if legacy_env else ""
            return Status.ok(f"set in {self.settings.env_file}{leftover}")
        legacy_env = self._legacy_env()
        if legacy_env:
            return Status.change(f"copy the existing password from {legacy_env} to {self.settings.env_file}")
        return Status.change(f"generate a password into {self.settings.env_file}")

    def apply(self) -> None:
        """Copy the older install's .env, or append a new random password keeping any other lines."""
        path = self.settings.env_file
        path.parent.mkdir(parents=True, exist_ok=True)
        legacy_env = self._legacy_env()
        if legacy_env and not path.exists():
            shutil.copy2(legacy_env, path)
            return
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        password = secrets.token_urlsafe(24)
        path.write_text(f"{existing}{PASSWORD_KEY}={password}\n", encoding="utf-8", newline="\n")


class ComposeFile:
    """compose.yml rendered from the template; a hand-edited copy is backed up to compose.yml.bak."""

    name = "compose.yml"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check(self) -> Status:
        """OK if the file matches the template for these settings."""
        path = self.settings.compose_file
        if not path.exists():
            return Status.change(f"write {path}")
        if path.read_text(encoding="utf-8") == render_compose(self.settings):
            return Status.ok("up to date")
        return Status.change(f"rewrite {path.name} from the template (old copy kept as {path.name}.bak)")

    def apply(self) -> None:
        """Write the rendered file."""
        _replace_file(self.settings.compose_file, render_compose(self.settings))


class ContainerClaudeSettings:
    """claude-settings.json, mounted into the container, pinning the plugin hooks' primary project."""

    name = "Container Claude settings"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check(self) -> Status:
        """OK if the file names the configured project."""
        path = self.settings.container_settings_file
        if not path.exists():
            return Status.change(f"write {path}")
        try:
            current = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return Status.change(f"rewrite {path.name}, which is not valid JSON")
        if current == json.loads(container_settings_json(self.settings)):
            return Status.ok(f"primaryProject {self.settings.project}")
        return Status.change(f"set primaryProject to {self.settings.project} in {path.name}")

    def apply(self) -> None:
        """Write the file."""
        if self.settings.container_settings_file.is_dir():
            raise StepError(f"{self.settings.container_settings_file} is a folder")
        _replace_file(self.settings.container_settings_file, container_settings_json(self.settings))


def packaged_bridge() -> str:
    """The bridge script as shipped in this package."""
    return resources.files("bm_server").joinpath("bm_bridge.py").read_text(encoding="utf-8")


class BridgeScript:
    """The BM_BIN bridge installed in the state folder, where code updates can't move it."""

    name = "Hook bridge"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def check(self) -> Status:
        """CHANGE if the installed copy is missing or differs from this version's."""
        path = self.settings.installed_bridge
        if not path.exists():
            return Status.change(f"install {path}")
        if path.read_text(encoding="utf-8") == packaged_bridge():
            return Status.ok(str(path))
        return Status.change(f"update {path} (old copy kept as {path.name}.bak)")

    def apply(self) -> None:
        """Write this version's bridge."""
        _replace_file(self.settings.installed_bridge, packaged_bridge())
