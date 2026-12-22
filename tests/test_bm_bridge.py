"""Run: uv run --no-project python -m unittest test_bm_bridge -v"""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from bm_server import bm_bridge as b

ROOT = r"C:\Users\someone\.claude\projects"


class TranslatePathTest(unittest.TestCase):
    """translate_path: host transcript paths to the container mount."""

    def test_transcript_under_projects_is_mapped(self):
        self.assertEqual(
            b.translate_path(ROOT + r"\C--Users-someone-projects\abc.jsonl", ROOT, "/claude/projects"),
            "/claude/projects/C--Users-someone-projects/abc.jsonl",
        )

    def test_case_and_slash_insensitive(self):
        self.assertEqual(
            b.translate_path("c:/users/SOMEONE/.claude/projects/x/y.jsonl", ROOT, "/m"),
            "/m/x/y.jsonl",
        )

    def test_macos_paths(self):
        mac_root = "/Users/someone/.claude/projects"
        self.assertEqual(
            b.translate_path(mac_root + "/-Users-someone-code/abc.jsonl", mac_root, "/claude/projects"),
            "/claude/projects/-Users-someone-code/abc.jsonl",
        )
        self.assertEqual(
            b.translate_path("/Users/someone/other/t.jsonl", mac_root, "/m"), "/Users/someone/other/t.jsonl"
        )

    def test_keeps_original_case_of_the_rest(self):
        self.assertEqual(b.translate_path(ROOT + r"\Mixed\Case.jsonl", ROOT, "/m"), "/m/Mixed/Case.jsonl")

    def test_outside_root_unchanged(self):
        for path in (
            r"C:\Users\someone\other\t.jsonl",
            r"C:\Users\someone\.claude\projectsX\t.jsonl",
            "",
            "/already/linux.jsonl",
        ):
            self.assertEqual(b.translate_path(path, ROOT, "/m"), path)


class TranslatePayloadTest(unittest.TestCase):
    """translate_payload: rewrite only transcript_path, pass anything else through."""

    def test_rewrites_only_transcript_path(self):
        raw = json.dumps({"transcript_path": ROOT + r"\p\s.jsonl", "cwd": r"C:\Users\someone\projects"}).encode()
        out = json.loads(b.translate_payload(raw, ROOT, "/claude/projects"))
        self.assertEqual(out["transcript_path"], "/claude/projects/p/s.jsonl")
        self.assertEqual(out["cwd"], r"C:\Users\someone\projects")

    def test_non_json_and_unchanged_payloads_pass_through_byte_for_byte(self):
        for raw in (b"", b"not json", b"[1,2]", b'{"session_id": "x"}'):
            self.assertIs(b.translate_payload(raw, ROOT, "/m"), raw)

    def test_utf8_bom_is_accepted(self):
        raw = "\ufeff".encode() + json.dumps({"transcript_path": ROOT + r"\a.jsonl"}).encode()
        self.assertEqual(json.loads(b.translate_payload(raw, ROOT, "/m"))["transcript_path"], "/m/a.jsonl")


class ProjectsDirTest(unittest.TestCase):
    """claude_projects_dir: default and CLAUDE_CONFIG_DIR."""

    def test_default_and_claude_config_dir(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            self.assertEqual(b.claude_projects_dir(), str(Path.home() / ".claude" / "projects"))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": r"D:\claude-alt"}):
            self.assertEqual(b.claude_projects_dir(), str(Path(r"D:\claude-alt") / "projects"))


class MainTest(unittest.TestCase):
    """main: runs podman exec with the arguments and translated stdin."""

    def test_runs_podman_with_args_and_translated_stdin(self):
        payload = json.dumps({"transcript_path": str(Path.home() / ".claude" / "projects" / "p" / "s.jsonl")}).encode()
        fake_stdin = mock.Mock()
        fake_stdin.closed = False
        fake_stdin.buffer.read.return_value = payload
        done = mock.Mock(stdout=b"ok", stderr=b"", returncode=0)
        with (
            mock.patch.object(b.sys, "stdin", fake_stdin),
            mock.patch.object(b.subprocess, "run", return_value=done) as run,
            mock.patch.object(b.sys, "stdout", mock.Mock()),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            code = b.main(["hook", "pre-compact", "--harness", "claude"])
        self.assertEqual(code, 0)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:5], [b.PODMAN, "exec", "-i", b.CONTAINER, "basic-memory"])
        self.assertEqual(cmd[5:], ["hook", "pre-compact", "--harness", "claude"])
        sent = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(sent["transcript_path"], f"{b.MOUNT}/p/s.jsonl")

    def test_missing_podman_exits_zero(self):
        fake_stdin = mock.Mock(closed=False)
        fake_stdin.buffer.read.return_value = b"{}"
        with (
            mock.patch.object(b.sys, "stdin", fake_stdin),
            mock.patch.object(b.subprocess, "run", side_effect=FileNotFoundError("podman")),
        ):
            self.assertEqual(b.main(["hook", "session-start"]), 0)


if __name__ == "__main__":
    unittest.main()
