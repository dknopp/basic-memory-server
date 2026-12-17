# Plan: macOS support for bm-server

## Goal

`uv run bm-server` should set up the same shared Basic Memory server on macOS as it does on Windows.
The blocker is networking. On macOS the Podman machine is an applehv or libkrun VM whose ports reach
the Mac only when they are *published* (through gvproxy), so `network_mode: host` leaves the server
unreachable at `127.0.0.1:8770`. macOS therefore gets a second compose layout: a compose network,
ports published on `127.0.0.1`, Basic Memory listening on `0.0.0.0` inside its container, and
Postgres reached by its service name.

The other macOS differences:

- The machine is rootless by default. That is fine with published ports, so the rootful warning
  applies only to the host-network layout.
- Only folders inside the machine's volume mounts (by default `$HOME`) can be bind-mounted. The
  notes folder, `~/.claude/projects` and this folder must be under one.
- `podman-restart.service` must be enabled for the machine's user (`systemctl --user`), with
  lingering, instead of system-wide.
- Nothing starts the machine at login unless Podman Desktop is set to. A launchd agent does it.

**Constraint:** the Windows output must not change. The host-network `compose.yml` renders
byte-for-byte as it does today, so the live setup still reports `ok` and nothing restarts.

## Data

- `OperatingSystem(Enum)`: `WINDOWS`, `MACOS`, `LINUX`; `OperatingSystem.from_platform(sys.platform)`.
- `NetworkMode(Enum)`: `HOST`, `PUBLISHED`. Its value is the template file name
  (`compose.host.yml`, `compose.published.yml`), so choosing a template is a lookup, not an if/elif.
- `PlatformProfile` (frozen dataclass): `system: OperatingSystem`, `uses_machine: bool`,
  `default_network: NetworkMode`, `needs_login_agent: bool`. A module-level
  `PROFILES: dict[OperatingSystem, PlatformProfile]`:
  - Windows: machine, host network, no agent
  - macOS: machine, published ports, agent
  - Linux: no machine, host network, no agent
- `Machine` (frozen dataclass, replacing the raw dicts from `podman machine list`): `name`, `running`,
  `memory_mib`, `rootful`, `vm_type`, `mounts: tuple[Mount, ...]`; `Machine.from_inspect(json)`.
  Methods: `shares(path) -> bool` (True for WSL, which mounts every drive; otherwise path is under a
  mount source) and `systemctl(*args) -> list[str]` (`podman machine ssh <name> systemctl [--user] ...`,
  `--user` when rootless). Behaviour lives with its data (Information Expert), and this also fixes the
  review's raw-dict finding.
- `Mount` (frozen dataclass): `source: str`, `target: str`.
- `Settings` gains `network: NetworkMode` and `launch_agents_dir: Path` (default
  `~/Library/LaunchAgents`, injected so tests use tmp_path).

## Modules and layers

The project is a command-line tool, so the layers are: `cli` (composition root, input and output),
the step modules (use cases), and the `Runner` and filesystem at the edge.

- `platforms.py` (new): `OperatingSystem`, `NetworkMode`, `PlatformProfile`, `PROFILES`. Data only.
- `machine.py` (new): `Mount`, `Machine`, `find_machine(runner)`, moved here from podman.py and
  returning `Machine | None`; `remove_reserved_name_file` and the scratch-folder `podman machine ssh`
  helper also move here. Knows how to read and address the Podman machine.
- `podman.py` (changed): the steps use `Machine`.
  - `PodmanInstalled`: no macOS refusal.
  - `MachineRunning`: warns on rootless only when the network mode is `HOST`.
  - `SharedFolders` (new step): FAIL if the notes folder, `~/.claude/projects` or the project folder
    is outside the machine's mounts. The fix (`podman machine init -v ...`) is in the message,
    because mounts can't change without re-creating the machine.
  - `RestartService`: takes `Machine | None` lookups instead of `uses_machine: bool`, uses
    `Machine.systemctl`, and for rootless machines also checks and enables lingering
    (`loginctl enable-linger`).
- `launch_agent.py` (new): `LoginAgent` step (macOS only). It writes
  `~/Library/LaunchAgents/local.bm-server.podman-machine.plist` (RunAtLoad,
  `podman machine start <name>`, with podman's absolute path) using `plistlib`, then runs
  `launchctl bootstrap gui/<uid> <plist>`. Check: OK when the plist exists with the same content.
- `files.py` (changed): `render_compose` picks the template from `settings.network`; the published
  template adds no new placeholders.
- `templates/compose.yml` → `templates/compose.host.yml` (renamed, content unchanged);
  `templates/compose.published.yml` (new).
- `cli.py` (changed): `--network {host,published}` (default from the profile). `build_steps` takes a
  `PlatformProfile` instead of a platform string and adds `SharedFolders` and `LoginAgent` where the
  profile says so.
- `bm_bridge.py`: no change. It already handles POSIX paths, since `_norm` is a no-op for them; a
  test confirms it.

### Published-ports compose (sketch)

- **postgres:** no `network_mode` and no port override (listens on 5432 inside the network),
  `ports: ["127.0.0.1:@PG_PORT@:5432"]`, `pg_isready -U basic_memory -d basic_memory`.
- **basic-memory:** `--host 0.0.0.0 --port @MCP_PORT@`, `ports: ["127.0.0.1:@MCP_PORT@:@MCP_PORT@"]`,
  `BASIC_MEMORY_DATABASE_URL: ...@postgres:5432/basic_memory`. Volumes, polling and environment are
  the same as the host layout.

## Dependencies

`cli` → step modules → `machine`, `platforms`, `config`, `runner.Runner` (Protocol),
`mcp_client`. Only `cli.main` chooses concrete things: `SubprocessRunner`,
`PROFILES[OperatingSystem.from_platform(sys.platform)]` and `Settings`. Steps receive the runner,
settings and profile by constructor. `LoginAgent` also receives the uid through `os.getuid` at
construction, as a parameter defaulted in cli, so tests pass a fixed one. Nothing imports `cli`.

## Patterns

- **Dict mapping instead of if/elif** (Separate Creation from Use): `PROFILES` and the
  `NetworkMode`-valued template names decide everything that differs by OS.
- **Information Expert:** `Machine.shares()` and `Machine.systemctl()`.
- Steps keep the existing check / apply Protocol. No Strategy classes for networking: a template
  choice is enough (KISS).

## Files

- New: `src/bm_server/platforms.py`, `src/bm_server/machine.py`, `src/bm_server/launch_agent.py`,
  `src/bm_server/templates/compose.published.yml`.
- Renamed: `templates/compose.yml` → `templates/compose.host.yml`.
- Changed: `podman.py` (about 300 lines now, smaller once the machine helpers move out), `files.py`,
  `cli.py`, `config.py`, `README.md`.
- Every module stays well under `max-module-lines = 600`.

## Tests

All without a Mac or real services, using the existing `FakeRunner` and `tmp_path`:

- `test_platforms.py`: `from_platform` for win32, darwin and linux; each profile's values.
- `test_machine.py`:
  - `Machine.from_inspect` with Windows (WSL) and macOS (applehv) inspect JSON fixtures, including
    mounts.
  - `shares()` inside, outside, the WSL case, and a path whose prefix matches only as text
    (`/Users/a` vs `/Users/ab`).
  - `systemctl()` with and without `--user`.
- `test_files.py`:
  - **Golden test:** the host render with the original Windows values equals a checked-in fixture,
    `tests/fixtures/compose.host.windows.yml`, so the Windows output can't drift.
  - The published render has no `network_mode`, publishes only on `127.0.0.1`, and reaches Postgres
    at `@postgres:5432`.
- `test_podman.py`:
  - `SharedFolders` OK and FAIL.
  - `RestartService` on a rootless machine: user service and linger, both checked and enabled.
  - `MachineRunning` doesn't warn on rootless with `PUBLISHED`.
- `test_launch_agent.py`: plist content via `plistlib.loads`, the `launchctl bootstrap` call, and a
  rerun that changes nothing.
- `test_cli.py`: macOS step list includes `SharedFolders` and `LoginAgent`; `--network` overrides the
  profile default.
- `test_bm_bridge.py`: a macOS transcript path (`/Users/someone/.claude/projects/...`) translates.

### Verifying without a Mac

The published layout can be checked inside the Windows Podman machine, next to the live setup:

1. Render `compose.published.yml` into a scratch folder with ports 8771 and 5434. Container names
   and the compose project (`-p bm-verify`) are changed in the scratch copy only.
2. Run `podman compose -p bm-verify up -d`, then from inside the machine
   (`podman machine ssh curl ...`) do the MCP initialize handshake on `127.0.0.1:8771`, and check
   that Basic Memory reached Postgres by service name (`basic-memory doctor` in the container).
3. Run `podman compose -p bm-verify down -v`, which deletes only the verify volumes.

That covers the compose file, service-name database access, binding to `0.0.0.0` and the published
ports. It can't cover gvproxy forwarding to macOS localhost, the `$HOME` mount, rootless user
systemd and linger, or launchd. Those need one run on a Mac, `uv run bm-server --check` then
`uv run bm-server`, and the plan lists them as open.

## Reference check

- `references/design-principles.md`:
  - **Start with the Data:** led to the `Machine`, `Mount`, `PlatformProfile` and `NetworkMode`
    types before any step changes.
  - **Separate Creation from Use:** led to the `PROFILES` dict, so cli no longer passes a
    platform string and an `uses_machine` flag.
  - **KISS/YAGNI:** removed an earlier idea of `--compose-project` and `--container-prefix`
    options, which only the no-Mac verification needed. That verification now edits a scratch copy
    of the rendered file instead.
- `references/code-quality.md`:
  - **Rule 3, no flags as parameters:** `RestartService(uses_machine: bool)` is replaced by a
    machine lookup and the profile.
  - **Rule 9, no bare primitives:** led to the `OperatingSystem` and `NetworkMode` enums instead of
    `sys.platform` strings.
  - **Rule 6, no parallel data:** led to `Mount` as one dataclass, not separate source and target
    lists.
- `references/dependency-injection.md`: no changes. Runner, settings, profile and uid are all passed
  in, and concrete choices stay in `cli.main`.
- `references/patterns/strategy.md`: confirmed that a dict lookup is enough. The layouts differ only
  in data (which template), not behaviour, so no Strategy Protocol.
- **Trade-offs accepted on purpose:**
  - `run_steps(apply_changes: bool)` and `summarize(check_only: bool)` keep their flags for now
    (rule 3). Changing them to a `Mode` enum is unrelated to macOS and can be its own small change.
  - Container names stay fixed (`basic-memory`, `basic-memory-postgres`), because `bm_bridge.py`
    and the live setup depend on them.

## Implementation notes (changes from the plan)

- **Shared folders:** `podman machine inspect` has no mount list (seen on Windows; unconfirmed on
  macOS), so `Mount` and `Machine.shares()` became `machine_sees()`, which runs
  `test -d <path>` inside the machine. It's simpler and works on any VM type.
- **Machine steps** moved to `machine_steps.py`, which keeps `podman.py` to Podman, containers and
  readiness. The output-tail helper became `CommandResult.summary()`.
- **`.gitignore`** patterns are now anchored (`/compose.yml`). The unanchored pattern had kept the
  compose template out of the first commit.
