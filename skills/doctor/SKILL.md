---
description: Diagnose problems with the Basic Memory server - container log errors, basic-memory doctor inside the container, whether the plugin hook bridge (BM_BIN) answers, the MCP registration and the local CLI's database. Use when Basic Memory search, saves or plugin hooks misbehave, or the user runs /bm-server:doctor.
argument-hint: "[bm-server options, e.g. --mcp-port 8771]"
allowed-tools: Bash(uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server *), Bash(podman logs *), Bash(podman ps *)
---

bm-server has already run in `--doctor` mode: every normal check, then read-only diagnostics. It changes nothing, and it keeps going past a failure so later diagnostics can explain it. Its output:

!`uv run --quiet --project "${CLAUDE_PLUGIN_ROOT}" bm-server --doctor $ARGUMENTS 2>&1 || true`


Explain the findings to the user, the most serious first:

1. For each `FAIL` and `warn`, say what it means and the likely cause, and give the fix as a command or a short step. Use what the output says. If the server log has errors, you may read more with `podman logs --tail 200 basic-memory` and `podman ps -a`.
2. If `basic-memory doctor` reports problems, give the commands it suggests. They run inside the container: prefix each with `podman exec basic-memory`.
3. For each `todo` step, say that `/bm-server:setup` would fix it.

Change nothing yourself: don't edit config files, restart containers or run the installer. Wait for the user to choose a fix.
