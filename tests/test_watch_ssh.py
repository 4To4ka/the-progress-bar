import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from watch_ssh import count_files, watch


class WatchSSH(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / ".progress.json"

    def read(self):
        return json.loads(self.file.read_bytes())["tasks"][0]

    def test_remote_command_without_network(self):
        folder = self.root / "some 'quoted' folder $foo"
        folder.mkdir()
        (folder / "secret.txt").touch()
        (folder / "empty").mkdir()
        (folder / "empty" / "nested").touch()
        with patch("watch_ssh.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=b"1\n")) as run:
            self.assertEqual(count_files("worker", str(folder), 4), 1)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:-1], ["ssh", "-o", "BatchMode=yes", "--", "worker"])
        self.assertEqual(run.call_args.kwargs["timeout"], 4)
        remote = shlex.split(argv[-1])
        self.assertEqual(remote[-1], str(folder))
        self.assertEqual(remote.pop(0), "python3")
        output = subprocess.check_output([sys.executable, *remote], timeout=10)
        self.assertEqual(output.strip(), b"1")
        with patch("watch_ssh.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=b"oops 1")):
            with self.assertRaises(ValueError):
                count_files("worker", "path", 1)

    def test_loss_recovery_and_overshoot(self):
        observed = []
        samples = [subprocess.TimeoutExpired("ssh", 2), 3, subprocess.CalledProcessError(1, "ssh"), 6, 12]
        with patch("watch_ssh.count_files", side_effect=samples), \
                patch("watch_ssh.time.sleep", side_effect=lambda _: observed.append(self.read())):
            watch("worker", "private-directory", file=self.file, timeout=2, interval=4, total=10)
        observed.append(self.read())
        self.assertEqual([t["status"] for t in observed], ["stale", "running", "stale", "running", "complete"])
        self.assertEqual([t.get("percent") for t in observed], [None, 30, 30, 60, 100])
        self.assertNotIn("value", observed[0]["metrics"]["files"])
        self.assertEqual(observed[2]["metrics"]["files"]["value"], 3)
        self.assertEqual(observed[-1]["metrics"]["files"]["history"], [3, 6, 12])
        self.assertEqual(observed[-1]["staleAfter"], 10)
        self.assertNotIn("private-directory", self.file.read_text(encoding="utf-8"))

    def test_unbounded_stop_does_not_finish(self):
        with patch("watch_ssh.count_files", return_value=0), patch("watch_ssh.time.sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                watch("worker", "path", file=self.file)
        task = self.read()
        self.assertEqual(task["status"], "running")
        self.assertNotIn("percent", task)
        self.assertEqual(task["metrics"]["files"]["value"], 0)

    def test_invalid_settings(self):
        for options in ({"total": 0}, {"timeout": -1}, {"interval": float("inf")}):
            with self.assertRaises(ValueError):
                watch("worker", "path", file=self.file, **options)
        self.assertFalse(self.file.exists())
