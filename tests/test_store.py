"""Exercise SQLite and the v1 adapter using only private temporary paths."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import progress
import progress_store as store
from terminal import Monitor


class Store(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "progress.db"
        self.export = self.root / "progress.json"
        env = patch.dict(os.environ, PBAR_SESSION="", PBAR_NO_BACKGROUND="1")
        env.start()
        self.addCleanup(env.stop)

    def publish(self, id="a", **fields):
        return progress.report(id, store=self.db, **fields)

    def feed(self):
        with store.transaction(self.db) as db:
            return [json.loads(row[0]) for row in db.execute("SELECT task_json FROM progress_feed")]

    def test_isolated_sessions_stable_runs_and_parent_references(self):
        for session in ("one", "two"):
            parent = self.publish("build", session=session, title="Build")
            child = self.publish("check", session=session, title="Check", parent="build", focus=True)
            self.assertEqual((child["parentRunId"], child["revision"]), (parent["runId"], 1))
        a, b, c, d = self.feed()
        self.assertNotEqual(a["runId"], c["runId"])
        self.assertEqual((b["parentRunId"], d["parentRunId"]), (a["runId"], c["runId"]))
        self.assertEqual((b["focused"], d["focused"]), (False, True))
        self.assertEqual(b["revision"], 2)
        self.assertNotIn("serverUrl", d)
        self.assertNotIn("ownerId", d)
        self.publish("check", session="two", replace=True, steps=["Read", "Write"], step=2)
        updated = self.feed()[-1]
        self.assertEqual((updated["runId"], updated["revision"]), (d["runId"], 2))
        snapshot = progress.load_snapshot(self.export)
        tasks = snapshot["tasks"]
        self.assertEqual(len({t["id"] for t in tasks}), 4)
        self.assertEqual(tasks[-1]["parent"], tasks[-2]["id"])
        self.assertEqual(snapshot["featured"], tasks[-1]["id"])
        with self.assertRaises(ValueError):
            self.publish("child", session="other", title="Unknown", parent="build")

    def test_append_atomic_measurements_and_rebuild_export(self):
        self.publish(title="Scan", metrics={"n": 1})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda value: self.publish(metrics={"n": value}), [1, 1, 2, 3, 4, 5]))
        task, = self.feed()
        self.assertEqual(task["revision"], 7)
        self.assertCountEqual(task["metrics"]["n"]["history"], [1, 1, 1, 2, 3, 4, 5])
        with self.assertRaises(ValueError):
            self.publish(metrics={"n": -3}, percent=120)
        self.assertEqual(self.feed(), [task])
        with redirect_stderr(StringIO()) as err, patch("progress.save", side_effect=PermissionError()):
            self.publish(metrics={"n": 8})
        self.assertIn("Saved in SQLite", err.getvalue())
        store.refresh_export(self.db)
        saved, = progress.load_snapshot(self.export)["tasks"]
        self.assertEqual(saved["metrics"]["n"]["history"].count(8), 1)

    def test_rollover_expiry_keeps_children_and_unfinished_states(self):
        now = time.time()
        with patch("time.time", return_value=now):
            self.publish(title="Main", status="complete", focus=True)
            self.publish("b", title="Child", parent="a", status="running", percent=100)
            for status in ("waiting", "stale", "paused", "failed"):
                self.publish(status, title=status, status=status)
        monitor = Monitor(self.export, managed=True)
        monitor.refresh(now+899, 0)
        self.assertEqual(len(monitor.tasks), 6)
        monitor.refresh(now+900, 0)
        self.assertEqual(len(monitor.tasks), 4)
        self.assertIsNone(monitor.tasks[0].parent)
        with patch("time.time", return_value=now+900):
            store.refresh_export(self.db)
        self.assertEqual({t["id"] for t in self.feed()}, {"b", "stale", "paused", "waiting"})
        self.assertNotIn("parentRunId", self.feed()[0])
        snapshot = progress.load_snapshot(self.export)
        self.assertNotIn("featured", snapshot)
        self.assertEqual(len(snapshot["tasks"]), 4)

    def test_101_runs_prioritize_active_and_never_lose_data(self):
        self.publish("old", title="Finished", percent=100)
        with redirect_stderr(StringIO()) as err:
            for i in range(101):
                self.publish(str(i), title="Item", status="running")
        self.assertIn("Limited JSON", err.getvalue())
        exported = progress.load_snapshot(self.export)["tasks"]
        self.assertEqual(len(exported), 100)
        self.assertTrue(all(t["status"] == "running" for t in exported))
        self.assertEqual(len(self.feed()), 102)

    def test_utf8_export_byte_limit(self):
        with redirect_stderr(StringIO()) as err:
            for i in range(69):
                self.publish(str(i), title="Unicode", steps=["🌐"*60]*32)
        self.assertIn("Limited JSON", err.getvalue())
        self.assertLessEqual(self.export.stat().st_size, progress.MAX_BYTES)
        self.assertLess(len(progress.load_snapshot(self.export)["tasks"]), 69)
        self.assertEqual(len(self.feed()), 69)

    def test_upgrade_does_not_replace_an_old_observers_file(self):
        old = progress._publish("old", {"title": "Running"}, file=self.export, start_watch=True)
        before = self.export.read_bytes()
        self.publish("new", title="Managed", percent=20)
        self.assertEqual(before, self.export.read_bytes())
        self.assertTrue((self.root / "progress.managed.json").is_file())
        progress._publish("old", {"status": "complete"}, file=self.export, owner=old["watchStartedAt"])
        self.publish("new", percent=25)
        self.assertEqual(next(t for t in self.feed() if t["id"] == "old")["status"], "complete")
        self.assertEqual(len(progress.load_snapshot(self.export)["tasks"]), 1)
        monitor = Monitor(self.export, managed=True)
        monitor.refresh(time.time(), 0)
        self.assertEqual(len(monitor.tasks), 2)

    def test_jsonl_and_observer_share_store_without_leaking_command(self):
        cli = [sys.executable, "-B", str(Path(progress.__file__)), "--store", str(self.db),
               "--session", "agent"]
        subprocess.run([*cli, "scan", "--title", "Scan", "--stream"], check=True,
                       input=b'{"value":7}\n{"value":7}\n', capture_output=True, timeout=15)
        result = subprocess.run([*cli, "child", "--title", "Child", "--run", sys.executable,
                                 "-c", "raise SystemExit(4)", "--file", "never-export-this"],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 4)
        first, second = self.feed()
        self.assertEqual(first["history"], [7, 7])
        self.assertEqual(second["status"], "failed")
        self.assertIn("finishedAt", second)
        self.assertNotIn("watchStartedAt", second)
        self.assertNotIn("never-export-this", self.export.read_text(encoding="utf-8"))

    def test_stopped_observer_cannot_overwrite_result(self):
        target = dict(store=self.db, session="agent")
        task = progress._publish("a", {"title": "Job"}, start_watch=True, **target)
        self.assertNotIn("watchStartedAt", self.feed()[0])
        progress.report("a", status="stale", **target)
        progress.report("a", status="failed", **target)
        late = progress._publish("a", {"status": "complete"}, owner=task["watchStartedAt"], **target)
        self.assertIsNone(late)
        self.assertEqual(self.feed()[0]["status"], "failed")
