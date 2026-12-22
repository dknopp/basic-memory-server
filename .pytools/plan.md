# Plan: bm-server as a Claude Code plugin

## Goal

Make this repository a Claude Code plugin, so the setup work for the Basic Memory plugin is something
Claude can run, explain and repair: `/bm-server:setup`, `/bm-server:check`, `/bm-server:doctor`.
The `bm-server` Python CLI stays the core and keeps working without Claude (`uv run bm-server`),
because relay, Antigravity and a fresh machine need the server before any plugin exists. The skills
only run the CLI and explain its output.

Three changes to the CLI come with it:

1. **A stable state folder.** Today `.env` (the Postgres password), `compose.yml`,
   `claude-settings.json` and the `BM_BIN` bridge all live next to the code (`PROJECT_ROOT`).
   - A plugin installed from git is copied to `~/.claude/plugins/cache/<marketplace>/<plugin>/<version>/`,
     so that folder changes on every update.
   - `${CLAUDE_PLUGIN_DATA}` (`~/.claude/plugins/data/<id>/`) survives updates but is deleted on
     uninstall. That would lose the password the database volume was created with, and standalone
     users don't have it.

   So all generated files and an installed copy of the bridge move to **`~/.bm-server/`**
   (`--state-dir`, or the `BM_SERVER_HOME` environment variable). `BM_BIN` points at
   `~/.bm-server/bm_bridge.py`, which survives updates, reinstalls and moving the checkout. An
   existing `.env` in the old location is copied across, never regenerated.

2. **A check on the local Basic Memory CLI** (the "step 5" cleanup). It warns if
   `~/.basic-memory/config.json`, or `BASIC_MEMORY_DATABASE_*` variables in the host's environment,
   point the Windows/macOS CLI at the container's Postgres. Two indexers with different paths for
   `main` would fight over one database. It reports with the fix and never edits that file: the
   user's CLI config isn't ours to rewrite.

3. **A `doctor` mode** with read-only diagnostics, used by `/bm-server:doctor`:
   - recent errors in the container logs
   - `basic-memory doctor` run inside the container
   - the bridge answering through `BM_BIN`
   - plus every normal check

What the docs settle (code.claude.com plugin reference, checked 2026-12-22):

- **No plugin-level `env`:** a plugin can't set `BM_BIN`, so it stays an installer step in the
  user's `settings.json`.
- **Local-path marketplaces run in place**, so `${CLAUDE_PLUGIN_ROOT}` is the checkout. Git
  marketplaces are copied to the versioned cache; both work once state is in `~/.bm-server`.
- **MCP registration stays in the installer.** A plugin `.mcp.json` would hard-code the port, and
  standalone users would still need `claude mcp add`. One owner avoids two registrations.
- **Skills:** `${CLAUDE_PLUGIN_ROOT}` and `$ARGUMENTS` expand in SKILL.md. `` !`cmd` `` injection
  runs before Claude sees the skill (as pytools does). Frontmatter supports `description`,
  `argument-hint`, `allowed-tools` and `disable-model-invocation`.
- **Manifests:** `plugin.json` needs only `name`, and the validator warns without `version`,
  `description` and `author`. `marketplace.json` needs `name`, `owner` and `plugins`.

## Data

- `Mode(Enum)` in `steps.py`: `INSTALL`, `CHECK`, `DOCTOR`, with `applies_changes` (True only for
  `INSTALL`). It replaces `run_steps(apply_changes: bool)` and `summarize(check_only: bool)`, the
  flag parameters left as a trade-off in the last two plans. With a third mode, an enum is clearly
  right.
- `Settings` (changed):
  - `state_dir: Path`, defaulting to `default_state_dir()`: `BM_SERVER_HOME`, else `~/.bm-server`.
  - `legacy_dir: Path | None`: `PROJECT_ROOT`, where older versions kept `.env`; `None` in tests.
  - `local_cli_config: Path`: `~/.basic-memory/config.json`.
  - `env_file`, `compose_file` and `container_settings_file` derive from `state_dir`.
  - `installed_bridge` is `state_dir / "bm_bridge.py"`, and `bm_bin` uses it.
  - `root` is removed; `PROJECT_ROOT` stays only as the legacy location.
- `LocalCliConfig` (frozen dataclass, `local_cli.py`): `backend: str`, `database_url: str | None`,
  `source: str` (config file or environment). `points_at(pg_port) -> bool` is the Information
  Expert for "is this our Postgres?".

## Modules and layers

The layers are the same as before: `cli` (composition root, input and output) → step modules
(use cases) → `Runner` and the filesystem (edge).

- `steps.py` (changed): `Mode`; `run_steps(steps, mode, report)`.
- `config.py` (changed): state folder, legacy folder and local CLI config paths.
- `bm_bridge.py` moves to `src/bm_server/bm_bridge.py`, as package data with the same content. It's
  still a stand-alone `uv run --script` file that uses only the standard library; tests import it as
  `bm_server.bm_bridge`.
- `files.py` (changed): two new steps.
  - `LegacyEnvFile` copies `<legacy_dir>/.env` into the state folder when the state folder has none.
    It runs before `EnvFile`, so an existing password is kept.
  - `BridgeScript` installs or updates `state_dir/bm_bridge.py` from the package copy, keeping a
    `.bak` when it replaces a different file.
- `local_cli.py` (new): `read_local_cli_config(path, environ) -> LocalCliConfig | None` and the
  `LocalCli` step. That step is OK if there is no config or the backend is SQLite, and WARN, with
  the fix, if it points at `127.0.0.1:<pg_port>`.
- `doctor.py` (new), with read-only steps used only in `Mode.DOCTOR`:
  - `ContainerLogs`: `podman logs --tail 200 basic-memory`. WARN with the count and the last
    `ERROR`/`Traceback` line.
  - `ContainerDoctor`: `podman exec basic-memory basic-memory doctor`. OK, or WARN with the problems
    it lists.
  - `BridgeAnswers`: runs the `BM_BIN` command from settings with `--version`. OK with the version,
    FAIL if the bridge can't reach the container.
- `cli.py` (changed):
  - `--check` and `--doctor` become a mutually exclusive group that sets the `Mode`.
  - `--state-dir` is new.
  - `build_steps(settings, runner, profile, mode, ...)` adds `LegacyEnvFile` and `BridgeScript`
    (before the Claude steps), `LocalCli`, and the doctor steps in `DOCTOR` mode.
- Plugin files, with no Python in them:
  - `.claude-plugin/plugin.json`: name `bm-server`, version kept equal to pyproject's, a
    description, an author, keywords, and a dependency on `basic-memory` from the `basicmachines-co`
    marketplace.
  - `.claude-plugin/marketplace.json`: one plugin at `./`, and
    `allowCrossMarketplaceDependenciesOn: ["basicmachines-co"]`, as pytools does.
- Skills:
  - `skills/check/SKILL.md` injects `uv run --project "${CLAUDE_PLUGIN_ROOT}" bm-server --check`
    and summarizes it. Read-only, so Claude may invoke it itself.
  - `skills/doctor/SKILL.md` injects `... bm-server --doctor $ARGUMENTS`. It explains each finding
    and suggests fixes; it changes nothing without the user.
  - `skills/setup/SKILL.md` has `disable-model-invocation: true`, because it changes the machine.
    It injects `--check` first, explains what will change, and asks only before disruptive options
    (`--machine-memory`, a `--network` change, anything restarting the containers). It then runs
    the install through the Bash tool (`allowed-tools` limited to that command) and reports the
    result. It reminds the user to restart Claude Code when `BM_BIN` or the MCP registration
    changed.

## Dependencies

- `cli.main` is still the only place that makes concrete choices: `SubprocessRunner`, the
  platform profile, `os.environ` (passed to `LocalCli`) and `Settings`.
- The new steps take `Runner` and `Settings` (and `environ: Mapping[str, str]` for `LocalCli`)
  by constructor.
- `doctor.py` reads `BM_BIN` through the existing `BmBinSetting` loader in `claude.py`, rather than
  re-parsing settings.json (no duplication).
- The skills depend only on the CLI's command line and output format, never on Python internals.

## Patterns

- **Mode enum instead of boolean flags** (code-quality rule 3).
- **Information Expert:** `LocalCliConfig.points_at()`.
- Steps keep the check / apply Protocol. Doctor steps are ordinary read-only steps with a no-op
  `apply()`, so they reuse `run_steps` and the output format. No new framework.

## Files

- New:
  - `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`
  - `skills/setup/SKILL.md`, `skills/check/SKILL.md`, `skills/doctor/SKILL.md`
  - `src/bm_server/local_cli.py`, `src/bm_server/doctor.py`
  - `tests/test_local_cli.py`, `tests/test_doctor.py`, `tests/test_plugin_files.py`
- Moved: `bm_bridge.py` → `src/bm_server/bm_bridge.py`; `tests/test_bm_bridge.py` imports from the
  package.
- Changed:
  - `src/bm_server/config.py`, `steps.py`, `files.py`, `cli.py`, `claude.py` (`bm_bin` uses
    `installed_bridge`)
  - `tests/test_files.py`; the Windows golden fixture's container-settings path moves to
    `~/.bm-server`, and the template itself is unchanged
  - `tests/test_cli.py`, `tests/test_steps.py`
  - `README.md`, `pyproject.toml` (version 0.2.0)
- Every module stays under 300 lines, well inside `max-module-lines = 600`.

### One-time effect on the live Windows setup

The first run moves state to `~/.bm-server`.

- `.env` is copied, not regenerated.
- `compose.yml` changes only in the host path of the `claude-settings.json` mount. Compose then
  recreates both containers once, keeping their named volumes, because the compose project name
  (`basic-memory-server`) is unchanged.
- `BM_BIN` changes to the installed bridge.

Old files in the checkout are left in place and listed for deletion. The setup skill says all this
before running.

## Tests

All with `FakeRunner`, `tmp_path` and injected environment mappings:

- `test_steps.py`: `run_steps` per `Mode` (INSTALL applies, CHECK and DOCTOR never apply, server
  steps are skipped after a pending change in CHECK and DOCTOR).
- `test_files.py`:
  - `LegacyEnvFile` copies the password once and never overwrites an existing state `.env`.
  - `BridgeScript` installs, leaves an identical copy alone, and backs up a different one.
  - The golden host render matches the updated fixture.
- `test_local_cli.py`:
  - OK with no config, with SQLite, and with Postgres pointing elsewhere.
  - WARN for a config at `127.0.0.1:<pg_port>`, and for `BASIC_MEMORY_DATABASE_URL` in the
    environment, which takes precedence.
  - Malformed JSON gives WARN, not a crash.
- `test_doctor.py`:
  - Logs with and without errors.
  - `basic-memory doctor` clean and with problems.
  - The bridge answering, failing, and with `BM_BIN` unset.
- `test_cli.py`:
  - `--check` and `--doctor` are mutually exclusive, and each maps to its `Mode`.
  - The doctor steps appear only in `DOCTOR`.
  - `--state-dir` and `BM_SERVER_HOME` set `state_dir`.
- `test_plugin_files.py`:
  - Both manifests parse and have the required fields.
  - `plugin.json`'s version equals pyproject's.
  - Each skill's frontmatter has a `description`, and its commands use `${CLAUDE_PLUGIN_ROOT}`.
  - `setup` has `disable-model-invocation: true`; `check` and `doctor` inject only read-only modes.
- **Manual, once:**
  - `claude plugin validate .`
  - Install from the local directory marketplace and run `/bm-server:check` and `/bm-server:doctor`.
  - Run `uv run bm-server` on the live setup to confirm the one-time migration (password kept,
    containers recreated once, search still works), then run `--check` for all `ok`.

## Reference check

- `references/design-principles.md`:
  - **Separate Creation from Use:** `os.environ` is injected into `LocalCli` from `cli.main`
    instead of read inside the step.
  - **Start with the Data:** led to the `LocalCliConfig` dataclass before the step, and to the
    state folder as a `Settings` field rather than paths computed in each step.
  - **KISS/YAGNI:** dropped an automatic "fix" for the local CLI config, which would edit a file we
    don't own, in favour of a WARN with the command. Also no plugin hooks and no `.mcp.json`.
- `references/code-quality.md`:
  - **Rule 3, no flags as parameters:** `Mode` replaces `apply_changes` and `check_only`.
  - **Rule 10, no dead code:** the review found `Machine.systemctl()` used only by tests. The plan
    reuses `BmBinSetting`'s loader in doctor instead of adding a second settings parser. Folding
    `RestartService` onto `Machine.systemctl()` is left for its own change, to keep this one about
    the plugin.
- `references/project-organization.md`: new modules are named for what they hold (`local_cli`,
  `doctor`), with no `utils` or `helpers` module. Absolute imports are unchanged.
- `references/error-handling.md`: "fail fast" and "don't catch what you can't handle" led to this:
  - Malformed `config.json` becomes a WARN at the edge (`read_local_cli_config` catches only
    `ValueError` and `OSError`).
  - Steps raise `StepError` only from `apply()`.
- **Trade-offs accepted on purpose:**
  - The dependency on the `basic-memory` plugin means installing bm-server also pulls the official
    plugin, which is the reason for this repo. The MCP server alone would work without it.
  - `build_steps(skip_claude: bool)` keeps its flag: it's a composition-root option, not behaviour
    inside a function.
  - The live setup's containers are recreated once by the state-folder move.
