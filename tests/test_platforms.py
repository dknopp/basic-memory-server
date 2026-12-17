"""Platform profiles and network modes."""

from __future__ import annotations

import pytest

from bm_server.platforms import PROFILES, NetworkMode, OperatingSystem, profile_for


@pytest.mark.parametrize(
    ("platform", "system"),
    [("win32", OperatingSystem.WINDOWS), ("darwin", OperatingSystem.MACOS), ("linux", OperatingSystem.LINUX)],
)
def test_from_platform(platform: str, system: OperatingSystem) -> None:
    assert OperatingSystem.from_platform(platform) is system


def test_unknown_platform_is_linux() -> None:
    assert OperatingSystem.from_platform("freebsd14") is OperatingSystem.LINUX


def test_every_system_has_a_profile() -> None:
    assert set(PROFILES) == set(OperatingSystem)
    for system, profile in PROFILES.items():
        assert profile.system is system


def test_macos_uses_published_ports_and_a_login_agent() -> None:
    profile = profile_for("darwin")
    assert profile.default_network is NetworkMode.PUBLISHED
    assert profile.uses_machine
    assert profile.checks_shared_folders
    assert profile.needs_login_agent


def test_windows_keeps_host_networking() -> None:
    profile = profile_for("win32")
    assert profile.default_network is NetworkMode.HOST
    assert profile.uses_machine
    assert not profile.needs_login_agent


def test_linux_has_no_machine() -> None:
    assert not profile_for("linux").uses_machine


def test_network_mode_options_round_trip() -> None:
    for mode in NetworkMode:
        assert NetworkMode.from_option(mode.option) is mode
    assert NetworkMode.PUBLISHED.value == "compose.published.yml"
