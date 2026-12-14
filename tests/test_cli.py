import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def run_cli(*args, data=""):
    return subprocess.run(
        [sys.executable, "-m", "rtseg", *args],
        input=data,
        capture_output=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


class CommandTests(unittest.TestCase):
    def test_prompt(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "my notes" / "新会议.txt"
            result = run_cli("demo", "--partials", "--txt", data=f'"{path}"\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [json.loads(s) for s in result.stdout.splitlines()]
            confirmed = [o["text"] for o in rows if o["type"] == "final"]
            self.assertEqual(len(confirmed), 4)
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(), confirmed)

    def test_pipe_requires_explicit_destination(self):
        result = run_cli("stream", "--txt", data='{"text":"hello","end_ms":42}\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("explicit", result.stderr)

    def test_external_asr_finishes_without_audio_dependencies(self):
        result = run_cli(
            "stream",
            "--plain",
            data='{"type":"partial","text":"hi","end_ms":100}\n'
            '{"text":"再见。谢谢！","end_ms":2000}\n',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["再见。", "谢谢！"])
