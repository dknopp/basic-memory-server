# Plan: bm-server installer

Turn the hand-built Basic Memory server setup (Podman, Postgres + pgvector, streamable-HTTP MCP,
Claude Code hooks through bm_bridge.py) into one command, `uv run bm-server`, that can be run again
safely, plus `--check`, which changes nothing.

## Structure (src/bm_server)

- `config.py`: `Settings` dataclass (paths, ports, project, image tag) and the derived file paths.
- `runner.py`: `Runner` protocol and `SubprocessRunner`; every external command goes through it so
  steps can be tested with a fake.
- `steps.py`: `Status` (OK / CHANGE / WARN / FAIL), the `Step` protocol (`name`, `check()`, `apply()`)
  and `run_steps()`, which checks each step, applies it in install mode, and re-checks.
- `files.py`: notes folder, `.env` password, `compose.yml` rendered from `templates/compose.yml`,
  container-only `claude-settings.json`.
- `podman.py`: Podman present, machine running, machine memory, containers up to date
  (compose config hash vs container label), server ready, podman-restart.service enabled.
- `claude.py`: MCP registration (`claude mcp`), `BM_BIN` in Claude Code's settings.json.
- `mcp_client.py`: minimal streamable-HTTP MCP client (initialize, tools/call) for the final search check.
- `cli.py`: argparse, builds the step list, prints results, exit codes.

## Rules

- Each step's check() is read-only; apply() makes one change and backs up any file it overwrites.
- Install mode stops at the first FAIL; check mode reports every step and changes nothing.
- No third-party runtime dependencies (standard library only), so `uv run` is quick on a fresh machine.

## Tests

Fake runner for the Podman and Claude steps, tmp_path for file steps, the compose template rendered
against the live values, the settings.json merge, SSE parsing in the MCP client, and run_steps().
