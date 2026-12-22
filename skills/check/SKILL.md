---
description: Check the Basic Memory server setup (Podman, Postgres + pgvector, MCP registration, plugin hook bridge) without changing anything. Use when the user asks whether Basic Memory or bm-server is set up, working or up to date, or runs /bm-server:check.
argument-hint: "[bm-server options, e.g. --mcp-port 8771]"
allowed-tools: Bash(uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server *)
---

bm-server has already checked the setup in `--check` mode, which changes nothing. Its output:

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server --check $ARGUMENTS 2>&1 || true`


Summarize it for the user in a few lines:

- Say whether everything is in place.
- List each `todo` step and what installing would change. Each `skip` step is checked only after those changes, so say that rather than treating it as a problem.
- Explain each `warn` and `FAIL` in plain words, with the fix the output gives.

Don't run anything else. If something would change, suggest `/bm-server:setup`. If a step failed or the cause isn't clear, suggest `/bm-server:doctor`.
