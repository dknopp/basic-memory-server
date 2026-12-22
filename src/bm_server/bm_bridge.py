#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""BM_BIN bridge: run Basic Memory plugin hook commands inside the basic-memory container.

The Basic Memory Claude Code plugin's hooks call `$BM_BIN hook <verb> ...` with the
hook JSON on stdin. Claude Code passes a Windows `transcript_path`, which the Linux
container cannot open. This bridge rewrites that path to where compose.yml mounts
the transcripts (read-only), then runs `podman exec -i basic-memory basic-memory ...`
with the same arguments, passing stdout, stderr and the exit code straight through.

  BM_BIN = "uv run --quiet --script ~/.bm-server/bm_bridge.py"   (bm-server installs it there)

Paths outside the Claude projects folder, and input that is not JSON, pass through
unchanged. Standard library only.

Overrides: BM_BRIDGE_CONTAINER (default basic-memory), BM_BRIDGE_MOUNT (default
/claude/projects), BM_BRIDGE_PODMAN (default podman).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

CONTAINER = os.environ.get("BM_BRIDGE_CONTAINER", "basic-memory")
MOUNT = os.environ.get("BM_BRIDGE_MOUNT", "/claude/projects").rstrip("/")
PODMAN = os.environ.get("BM_BRIDGE_PODMAN", "podman")
PATH_FIELDS = ("transcript_path",)


def claude_projects_dir() -> str:
    """The host folder Claude Code keeps transcripts in, as Claude Code resolves it."""
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir is not None else Path.home() / ".claude"
    return str(base / "projects")


def _norm(path: str) -> str:
    return path.replace("\\", "/").rstrip("/")


def translate_path(path: str, host_root: str, mount: str = MOUNT) -> str:
    """Map a host path under `host_root` to the container mount; anything else is unchanged."""
    if not path:
        return path
    norm_path, norm_root = _norm(path), _norm(host_root)
    if norm_path.casefold() == norm_root.casefold():
        return mount
    prefix = norm_root + "/"
    if norm_path.casefold().startswith(prefix.casefold()):
        return f"{mount}/{norm_path[len(prefix) :]}"
    return path


def translate_payload(raw: bytes, host_root: str, mount: str = MOUNT) -> bytes:
    """Rewrite transcript paths in the hook JSON; return the input unchanged if it isn't JSON."""
    try:
        payload = json.loads(raw.decode("utf-8-sig") or "null")
    except (UnicodeDecodeError, ValueError):
        return raw
    if not isinstance(payload, dict):
        return raw
    changed = False
    for field in PATH_FIELDS:
        value = payload.get(field)
        if isinstance(value, str):
            new = translate_path(value, host_root, mount)
            if new != value:
                payload[field] = new
                changed = True
    return json.dumps(payload).encode("utf-8") if changed else raw


def main(argv: list[str]) -> int:
    """Forward `basic-memory <argv>` into the container with the translated hook JSON on stdin."""
    raw = b"" if sys.stdin is None or sys.stdin.closed else sys.stdin.buffer.read()
    try:
        hook_input = translate_payload(raw, claude_projects_dir())
    except Exception:  # noqa: BLE001 - never let the bridge break a hook
        hook_input = raw
    cmd = [PODMAN, "exec", "-i", CONTAINER, "basic-memory", *argv]
    try:
        result = subprocess.run(cmd, check=False, input=hook_input, capture_output=True)
    except OSError as exc:
        sys.stderr.write(f"bm_bridge: could not run podman: {exc}\n")
        return 0
    sys.stdout.buffer.write(result.stdout)
    sys.stdout.flush()
    sys.stderr.buffer.write(result.stderr)
    return result.returncode


if __name__ == "__main__":
    # Not argparse: every argument is forwarded to basic-memory unchanged.
    sys.exit(main(sys.argv[1:]))  # noqa: TID251
