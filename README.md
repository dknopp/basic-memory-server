# basic-memory-server

Runs [Basic Memory](https://github.com/basicmachines-co/basic-memory) as one shared MCP server
(streamable HTTP) on Postgres 17 with pgvector, in Podman, and connects Claude Code to it. Every local
agent (Claude Code, relay, Antigravity and others) talks to the same server at
`http://127.0.0.1:8770/mcp`. A search there takes about 50-80 ms, against about 10 s for each
Basic Memory CLI call.

It's both a command-line installer (`bm-server`) and a Claude Code plugin whose skills run that
installer and explain its output. The installer works without Claude Code.

## Install

You need [Podman](https://podman.io), a compose provider (`podman compose version` must work), and
[uv](https://docs.astral.sh/uv/). Then create the Podman machine once:

| Platform | Setup |
|---|---|
| Windows | Podman Desktop, then `podman machine init --rootful --now` |
| macOS | `brew install podman docker-compose uv` (or Podman Desktop), then `podman machine init --now`. Keep the notes folder, `~/.claude` and this folder under your home folder, which the machine shares. |
| Linux | Podman and podman-compose from your distribution; no machine needed |

Then, from this folder:

```
uv run bm-server            # install or update; changes only what is missing or different
uv run bm-server --check    # report what would change; change nothing
uv run bm-server --doctor   # --check plus diagnostics; change nothing
```

### As a Claude Code plugin

From a clone (it runs in place, so `git pull` updates it):

```
claude plugin marketplace add <path to this folder>
claude plugin install bm-server@bm-server
```

Or straight from GitHub: `/plugin install bm-server --marketplace dknopp/basic-memory-server`.
Installing it also installs the official `basic-memory` plugin, whose hooks this setup serves.

| Skill | What it does |
|---|---|
| `/bm-server:setup [options]` | Runs `--check`, asks before anything disruptive (recreating containers, `--machine-memory`, new ports), installs, and says when to restart Claude Code. Runs only when you type it. |
| `/bm-server:check [options]` | Runs `--check` and summarizes it. |
| `/bm-server:doctor [options]` | Runs `--doctor` and explains each finding with its fix. Changes nothing. |

Options are the installer's own, such as `--machine-memory 4096`.

Run it again whenever you like: each step checks what is there first. It prints one line per step:

| Label | Meaning |
|---|---|
| `ok` | already in place |
| `done` | changed in this run |
| `todo` | `--check` only: the step would change something |
| `warn` | works, but worth knowing |
| `skip` | `--check` only: depends on a change above, so it can't be checked yet |
| `FAIL` | stops the run (`--doctor` keeps going); the message says what to fix |

`--check` and `--doctor` exit with 0 if everything is in place, 1 if something would change, and 2
on a failure.

Generated files live in **`~/.bm-server`** (`--state-dir`, or the `BM_SERVER_HOME` environment
variable): `.env`, `compose.yml`, `claude-settings.json` and the installed `bm_bridge.py`. They
stay outside the code, so updating or reinstalling the plugin (a new versioned folder) or deleting
the clone never moves or loses the Postgres password. Versions before 0.2 kept them in this folder:
the first run copies the old `.env` across, recreates the containers once for the new mount path
(the volumes are kept), and says when the old `.env` can be deleted.

## What it sets up

1. **Podman:** Podman and compose are installed. On Windows and macOS the machine is running, and a
   warning appears below 4 GiB of memory. `--machine-memory 4096` changes the memory, which stops and
   restarts the machine.
2. **Notes folder:** `~/basic-memory` by default (`--notes-dir`), mounted at `/app/data/basic-memory`.
   On macOS a further step checks that it, `~/.claude/projects` and this folder are visible inside the
   machine. The machine's shared folders can only be set when it is created.
3. **`.env`:** a generated Postgres password, or the one an older install kept in this folder. An
   existing password is never replaced, because the database volume keeps the password it was
   created with.
4. **`compose.yml`:** rendered from one of two templates in [src/bm_server/templates](src/bm_server/templates),
   chosen by `--network`:
   - `host` (the default on Windows and Linux): containers share the VM's network.
   - `published` (the default on macOS): a compose network, with ports published on `127.0.0.1`
     and Postgres reached by its service name.

   The template is filled with this machine's paths, ports (`--mcp-port`, `--pg-port`), image tag (`--image-tag`) and project
   (`--project`). A hand-edited copy is kept as `compose.yml.bak` before it is replaced, so make
   lasting changes in the template.
5. **`claude-settings.json`:** mounted into the container. It pins the Basic Memory plugin hooks'
   `primaryProject`, because Claude Code's own settings validator rejects a `basicMemory` block.
6. **Containers:** runs `podman compose up -d` when a container is missing, stopped, or older than
   `compose.yml`. It compares against compose's config hash, so a run with no changes doesn't
   restart anything.
7. **Server ready:** waits until Postgres reports healthy and the MCP endpoint answers.
8. **Restart at boot:** enables `podman-restart.service`, so the `restart: always` containers
   come back after a reboot. It's the system service in a rootful machine (Windows). In a rootless
   machine (macOS) or on Linux it's the user's service, plus lingering, so it starts without a login.
   On macOS a launchd agent (`~/Library/LaunchAgents/local.bm-server.podman-machine.plist`) also
   starts the machine at login.
9. **Claude Code:** registers the `basic-memory` MCP server at user scope, installs
   [bm_bridge.py](src/bm_server/bm_bridge.py) as `~/.bm-server/bm_bridge.py`, and sets `env.BM_BIN`
   in `~/.claude/settings.json` to run it. Your other settings are kept, and `settings.json.bak`
   holds the previous file. `--skip-claude` leaves Claude Code alone.
10. **Local Basic Memory CLI:** warns if `~/.basic-memory/config.json` or `BASIC_MEMORY_DATABASE_*`
    variables point your own `basic-memory` CLI at the server's Postgres. The CLI sees the notes at
    a host path and the server at `/app/data/basic-memory`, so the two would fight over one index.
    It never edits that file.
11. **Search:** runs `bm_search` twice through the server and reports the times.

`--doctor` adds three read-only diagnostics: errors in the last 200 server log lines,
`basic-memory doctor` run inside the container, and the `BM_BIN` command answering `--version`
through the container, as the plugin's hooks will call it.

## Why it is set up this way

- **Host networking on Windows:** Podman's rootful WSL machine publishes ports as firewall rules, not
  as a listening socket, so WSL never forwards them to Windows localhost. Services that listen
  directly in the VM are forwarded.
- **Published ports on macOS:** the VM's own localhost never reaches the Mac, but ports published
  on `127.0.0.1` are forwarded by gvproxy. Basic Memory listens on `0.0.0.0` inside its container's
  own network namespace, so only the published `127.0.0.1` port reaches it.
- **Polling:** edits made on the host through the VM's shared folders (the `C:\` mount, or virtiofs
  on macOS) don't reliably raise file events in the VM, so the server runs with
  `WATCHFILES_FORCE_POLLING=true`. Changes show up in about 7 s.
- **MCP registration and `BM_BIN` stay in the installer, not the plugin:** a plugin can't set
  environment variables for other plugins' hooks, and a plugin `.mcp.json` would fix the port while
  standalone users would still need `claude mcp add`.
- **bm_bridge.py:** the Basic Memory Claude Code plugin's hooks call `$BM_BIN hook ...`. The bridge
  runs those calls inside the container and rewrites the hook's Windows `transcript_path` to the
  read-only `/claude/projects` mount.
- **`podman machine ssh` on Windows** writes the machine's host key to a file named `NUL` in the
  current folder, so bm-server runs it from a temporary folder and deletes that file.
- **A container, not a Windows service:** uv trampolines and the venv Python fail to start from a
  hidden Windows scheduled task.
- **Don't toggle Podman user-mode networking:** turning it off deleted `/etc/resolv.conf` in the
  machine. `wsl --terminate podman-machine-default` and a restart regenerated it.
- **Licensing:** this installer runs the published Basic Memory image and never imports
  `basic_memory`, so its license is a free choice. It uses Basic Memory's own, the AGPL.

## Development

```
uv sync
uv run pytest -q
uv run pre-commit run --all-files
```

`tests/fixtures/compose.host.windows.yml` is the exact Windows output. A test fails if the host
template changes it, because any change would restart the containers of existing installs.

| Path | What |
|---|---|
| `src/bm_server/cli.py` | arguments, step order, output and exit codes |
| `src/bm_server/steps.py` | the check / apply / re-check model |
| `src/bm_server/files.py` | notes folder, `.env`, `compose.yml`, `claude-settings.json`, the installed bridge |
| `src/bm_server/platforms.py` | what differs by operating system, as data (`PROFILES`) |
| `src/bm_server/machine.py` | the Podman machine: finding it, its state, running commands inside it |
| `src/bm_server/machine_steps.py` | machine running, memory, shared folders, restart service |
| `src/bm_server/launch_agent.py` | macOS launchd agent that starts the machine at login |
| `src/bm_server/podman.py` | Podman itself, containers, readiness |
| `src/bm_server/claude.py` | MCP registration, `BM_BIN`, the final search |
| `src/bm_server/local_cli.py` | the check on the host's own Basic Memory CLI |
| `src/bm_server/doctor.py` | `--doctor` diagnostics |
| `src/bm_server/mcp_client.py` | minimal streamable-HTTP MCP client (standard library only) |
| `src/bm_server/bm_bridge.py` | the `BM_BIN` bridge for the plugin hooks (a standalone uv script) |
| `.claude-plugin/`, `skills/` | the Claude Code plugin |

## License

[GNU Affero General Public License v3.0 only](LICENSE) (`AGPL-3.0-only`), the same as Basic Memory.
