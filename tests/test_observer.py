"""Time estimates are independent of real process completion."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from progress import report
from terminal_view import Reading


CLI = Path(__file__).resolve().parents[1] / "progress.py"


class Observation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "data.json"
        self.cli = [sys.executable, "-B", str(CLI), "build", "--file", str(self.path)]

    def task(self):
        task, = json.loads(self.path.read_bytes())["tasks"]
        return task

    def wait_for(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if self.path.exists() and condition(self.task()):
                return self.task()
            time.sleep(.025)
        self.fail("Observer did not publish the expected update")

    def test_deadline_survives_metric_changes_and_only_explicit_estimates_reset_it(self):
        def publish(now, **fields):
            with patch("progress.time.time", return_value=now):
                return report("build", file=self.path, **fields)

        publish(100, title="Build", eta=10)
        task = publish(104, percent=30)
        self.assertEqual(task["etaSetAt"], 100)
        self.assertEqual(Reading(task, 106).time, "~4s left")
        late = Reading(task, 110)
        self.assertEqual((late.time, late.status, late.percent), ("ETA passed", "running", "30%"))
        self.assertEqual(Reading(dict(task, view={"time": "elapsed"}), 111).time, "11s elapsed")
        self.assertEqual(Reading(dict(task, view={"time": "none"}), 111).time, "")
        self.assertEqual(Reading(dict(task, staleAfter=5), 110).status, "stale")
        updated = publish(115, eta=15)
        self.assertEqual(Reading(updated, 120).time, "~10s left")
        cleared = publish(121, clear_eta=True)
        self.assertNotIn("etaSetAt", cleared)
        self.assertEqual(Reading(cleared, 122).time, "22s elapsed")

    def test_child_overrun_renewal_and_verified_exit(self):
        # A pipe gives the test full control over when the real process exits.
        with subprocess.Popen([*self.cli, "--title", "Build", "--eta", "0", "--stale-after", "1.5",
                               "--run", sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as runner:
            try:
                task = self.wait_for(lambda t: t["updatedAt"] > t["startedAt"])
                self.assertEqual(task["startedAt"], task["etaSetAt"])
                self.assertEqual(Reading(task, time.time()).time, "ETA passed")
                report("build", file=self.path, eta=300, percent=45)
                self.assertFalse(Reading(self.task(), time.time()).overdue)
                self.assertIsNone(runner.poll())
            finally:
                runner.communicate(b"finish\n", timeout=10)
        self.assertEqual(runner.returncode, 0)
        task = self.task()
        self.assertEqual((task["status"], task["percent"]), ("complete", 45))
        self.assertTrue({"eta", "etaSetAt", "watchStartedAt"}.isdisjoint(task))

    def test_failures_preserve_exit_code_and_keep_command_out_of_snapshot(self):
        for command, expected in [
                ([sys.executable, "-c", "raise SystemExit(7)", "private-argument"], 7),
                ([str(self.path.parent / "missing-program")], 127)]:
            with self.subTest(command=command):
                result = subprocess.run([*self.cli, "--title", "Build", "--eta", "300", "--run", *command],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual(self.task()["status"], "failed")
                self.assertNotIn("eta", self.task())
                self.assertNotIn(b"private-argument", self.path.read_bytes())

    def test_detached_command_cannot_overwrite_a_later_result(self):
        with subprocess.Popen([*self.cli, "--title", "Build", "--eta", "90",
                               "--run", sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as runner:
            try:
                self.wait_for(lambda t: "watchStartedAt" in t)
                duplicate = subprocess.run([*self.cli, "--run", sys.executable, "-c", "print('duplicate')"],
                                           capture_output=True, timeout=10)
                self.assertEqual(duplicate.returncode, 2)
                self.assertEqual(duplicate.stdout, b"")
                report("build", file=self.path, status="stale", note="Tracking stopped")
                report("build", file=self.path, status="running", note="New observation", eta=10)
                before = self.path.read_bytes()
            finally:
                runner.communicate(b"finish\n", timeout=10)
        self.assertEqual(runner.returncode, 0)
        self.assertEqual(self.path.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt" or hasattr(os, "pidfd_open") or hasattr(select, "kqueue"),
                         "Requires OS process handles")
    def test_pid_exit_without_result_and_detaching_without_killing(self):
        for detach in (False, True):
            with self.subTest(detach=detach), subprocess.Popen(
                    [sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as child:
                watcher = subprocess.Popen([*self.cli, "--title", "Build", "--eta", "60",
                                            "--stale-after", "1.5", "--watch-pid", str(child.pid)])
                try:
                    self.wait_for(lambda task: "watchStartedAt" in task)
                    if detach:
                        report("build", file=self.path, status="stale", note="Stopped")
                        self.assertEqual(watcher.wait(timeout=8), 0)
                        self.assertIsNone(child.poll())
                        self.assertEqual(self.task()["status"], "stale")
                    else:
                        child.communicate(b"finish\n", timeout=8)
                        self.assertEqual(watcher.wait(timeout=8), 0)
                        self.assertEqual(self.task()["status"], "waiting")
                        self.assertIn("exited", self.task()["note"])
                    self.assertNotIn("watchStartedAt", self.task())
                    self.assertNotIn("eta", self.task())
                finally:
                    if child.poll() is None:
                        child.communicate(b"finish\n", timeout=8)
                    watcher.wait(timeout=8)

    def test_command_flags_cannot_come_from_data(self):
        for args in (["--json", '{"run":["echo","bad"]}'], ["--watch-pid", "0"],
                     ["--run"], ["--stream", "--run", "echo", "bad"]):
            result = subprocess.run([*self.cli, "--title", "Build", *args], capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(self.path.exists())
