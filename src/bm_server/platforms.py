"""What differs between operating systems, as data: one profile per OS."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class OperatingSystem(Enum):
    """The operating systems bm-server knows about."""

    WINDOWS = "windows"
    MACOS = "macos"
    LINUX = "linux"

    @classmethod
    def from_platform(cls, platform: str) -> OperatingSystem:
        """Map a `sys.platform` value; anything unknown is treated as Linux."""
        return {"win32": cls.WINDOWS, "darwin": cls.MACOS}.get(platform, cls.LINUX)


class NetworkMode(Enum):
    """How the containers are reached from the host; the value is the compose template's file name."""

    HOST = "compose.host.yml"  # containers share the (VM's) network; works where the VM forwards its localhost
    PUBLISHED = "compose.published.yml"  # compose network, ports published on 127.0.0.1

    @property
    def option(self) -> str:
        """The name used on the command line."""
        return self.name.lower()

    @classmethod
    def from_option(cls, option: str) -> NetworkMode:
        """Parse a command-line name such as 'published'."""
        return cls[option.upper()]


@dataclass(frozen=True)
class PlatformProfile:
    """How setup works on one operating system."""

    system: OperatingSystem
    uses_machine: bool  # containers run in a Podman machine VM
    default_network: NetworkMode
    checks_shared_folders: bool  # bind mounts only work for folders the VM shares
    needs_login_agent: bool  # nothing else starts the machine at login


PROFILES: dict[OperatingSystem, PlatformProfile] = {
    # WSL mounts every drive, and only the VM's own listening sockets reach Windows localhost.
    OperatingSystem.WINDOWS: PlatformProfile(
        OperatingSystem.WINDOWS,
        uses_machine=True,
        default_network=NetworkMode.HOST,
        checks_shared_folders=False,
        needs_login_agent=False,
    ),
    # applehv/libkrun VM: only published ports reach the Mac (through gvproxy); only $HOME is shared.
    OperatingSystem.MACOS: PlatformProfile(
        OperatingSystem.MACOS,
        uses_machine=True,
        default_network=NetworkMode.PUBLISHED,
        checks_shared_folders=True,
        needs_login_agent=True,
    ),
    OperatingSystem.LINUX: PlatformProfile(
        OperatingSystem.LINUX,
        uses_machine=False,
        default_network=NetworkMode.HOST,
        checks_shared_folders=False,
        needs_login_agent=False,
    ),
}


def profile_for(platform: str) -> PlatformProfile:
    """The profile for a `sys.platform` value."""
    return PROFILES[OperatingSystem.from_platform(platform)]
