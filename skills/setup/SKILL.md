---
description: Install or update the Basic Memory server (Podman, Postgres + pgvector, MCP registration, plugin hook bridge) by running the bm-server installer.
argument-hint: "[bm-server options, e.g. --machine-memory 4096 --notes-dir ~/notes]"
disable-model-invocation: true
allowed-tools: Bash(uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server *)
---

Set up Basic Memory as a shared MCP server with bm-server. The options the user gave: `$ARGUMENTS`

## Step 1: what would change

bm-server has already checked the setup with those options in `--check` mode, which changes nothing:

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server --check $ARGUMENTS 2>&1 || true`


If the last line says everything is in place, tell the user so and stop.

If a step failed, explain the failure and its fix. Then stop, unless the fix is one of the options described in Step 2.

## Step 2: confirm disruptive changes

List the `todo` steps in plain words. Ask the user to confirm before running the installer when any of these would happen:

- **Containers** would be created or recreated: Basic Memory is unavailable for about a minute, and any open MCP session has to reconnect. The notes and the database volumes are kept.
- `--machine-memory` is given: the Podman machine restarts, which stops every container in it, not only Basic Memory's.
- `--network` differs from the platform default, or `--mcp-port` or `--pg-port` change: other clients pointed at the old address stop working until they are updated.
- **Postgres password** says it will *generate* a password while the `basic-memory-server_basic_memory_pg` volume already exists: the existing database would reject the new password. Stop and ask the user where their old `.env` is.

If there is a `warn` the user could fix with an option, such as machine memory, mention the option, but don't add it unless they agree.

When nothing disruptive is pending, go straight to Step 3.

## Step 3: install

Run the installer with the Bash tool, with the same options and a 10-minute timeout. The first run pulls the images, which can take several minutes.

```
uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server $ARGUMENTS
```

## Step 4: report

- Summarize what changed (`done` lines) and any `warn` lines, with their fixes.
- If a step failed, explain it and suggest `/bm-server:doctor`.
- If the **Claude Code MCP server** or **BM_BIN for plugin hooks** step changed, tell the user to restart Claude Code. The MCP server and the Basic Memory plugin's hooks are only picked up at startup.
- If the **Postgres password** step says an old `.env` can be deleted, pass that on. Leave it to the user: it is the only other copy of the password.
