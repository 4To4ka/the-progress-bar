"""Compatibility and failure cases shared by the public reporter and CLI."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from progress import report


CLI = Path(__file__).resolve().parents[1] / "progress.py"
LIMIT = 512 * 1024


class ReporterContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "snapshot.json"

    def publish(self, **fields):
        return report("job", file=self.path, **fields)

    def read(self):
        return json.loads(self.path.read_bytes())

    def cli(self, *args, data=b"", code=0):
        result = subprocess.run(
            [sys.executable, "-B", str(CLI), "job", "--file", str(self.path), *args],
            input=data, capture_output=True, timeout=20, cwd=self.path.parent,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def reject(self, **fields):
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.publish(**fields)
        self.assertEqual(self.path.read_bytes(), original)

    def test_append_to_legacy_series_and_update_fraction(self):
        task = {"id": "job", "title": "Training", "display": "loss", "percent": 35,
                "value": 89, "history": list(range(90)), "startedAt": 123}
        self.path.write_text(json.dumps({"version": 1, "tasks": [task]}), encoding="utf-8")
        # A repeated observation is still a sample. Cosmetic changes are not.
        self.cli("--value", "89", "--label", "Validation", "--current", "4", "--total", "10")
        updated = self.publish(view={"main": "value", "visual": "value"}, percent=42)
        self.assertEqual(updated["history"], list(range(1, 90)) + [89])
        self.assertEqual(updated["startedAt"], 123)
        self.assertEqual(updated["percent"], 42)
        self.assertNotIn("percent", self.publish(current=5))

    def test_replace_child_preserves_identity_and_focus(self):
        parent = report("parent", file=self.path, title="Project", focus=True)
        with patch("progress.time.time", return_value=123):
            child = self.publish(title="Part", shortTitle="P", parent="parent", status="failed",
                                 note="Retry", metrics={"n": 2}, view={"main": "n"},
                                 staleAfter=30, eta=55, elapsed=3, percent=20)
        self.assertEqual(self.read()["featured"], "parent")
        self.cli("--replace", "--display", "steps", "--steps", "Read", "Write", "--step", "2", "--focus")
        self.publish(steps=["Verify"])
        snapshot = self.read()
        self.assertEqual(snapshot["featured"], "job")
        stored_parent, stored_child = snapshot["tasks"]
        self.assertEqual(stored_parent, parent)
        for key in ("id", "title", "shortTitle", "parent", "startedAt"):
            self.assertEqual(stored_child[key], child[key])
        for key in ("metrics", "view", "note", "eta", "elapsed", "percent", "staleAfter"):
            self.assertNotIn(key, stored_child)
        self.assertEqual(stored_child.get("status", "running"), "running")
        self.assertEqual(stored_child["step"], 1)

    def test_parent_with_children_cannot_become_child(self):
        self.publish(title="Project")
        report("child", file=self.path, title="Part", parent="job", focus=True)
        report("other", file=self.path, title="Other")
        self.reject(parent="other", focus=True)
        self.reject(parent="missing", replace=True)

    def test_missing_measurements_and_independent_unit_changes(self):
        task = self.publish(title="Run", value=0, metricUnit="W",
                            metrics={"rate": {"label": "Rate", "unit": "MB/s"}, "count": 0},
                            view={"main": "rate", "visual": "rate"})
        self.assertNotIn("value", task["metrics"]["rate"])
        self.assertFalse(task["metrics"]["rate"].get("history"))
        self.publish(metrics={"rate": {"history": [2, 0]}})
        task = self.publish(metrics={"rate": {"label": "Speed", "precision": 2}},
                            view={"accent": "blue"})
        self.assertEqual(task["metrics"]["rate"]["value"], 0)
        self.assertEqual(task["metrics"]["rate"]["history"], [2, 0])
        task = self.publish(metrics={"rate": {"unit": "GB/s"}})
        self.assertNotIn("value", task["metrics"]["rate"])
        self.assertFalse(task["metrics"]["rate"].get("history"))
        self.assertEqual(task["history"], [0])
        self.assertEqual(task["metrics"]["count"]["history"], [0])
        task = self.publish(metricUnit="kW", metrics={"rate": 1.25})
        self.assertNotIn("value", task)
        self.assertFalse(task.get("history"))
        self.assertEqual(task["metrics"]["rate"]["history"], [1.25])

    def test_speed_inference_and_historical_samples(self):
        self.publish(title="Job")
        self.reject(metricUnit="MB/s", value=-1)
        self.publish(display="metric", value=-1)
        self.reject(display="speed", value=1)
        self.assertEqual(self.publish(display="speed", metricUnit="MB/s", value=0)["history"], [0])

    def test_invalid_patch_never_partially_commits(self):
        self.publish(title="Scan", metrics={"n": 1})
        for bad in (
            {"step": True, "steps": ["A"]}, {"steps": ["A"] * 33}, {"eta": -1},
            {"title": "x" * 121}, {"unit": "   "}, {"value": 10**15 + 1},
            {"metrics": {"n": 2, "unexpected.name": 5}}, {"metrics": {"n": {"precision": True}}},
            {"metrics": {"n": {"history": [1, False]}}}, {"view": {"secondary": "{{n}}"}},
            {"view": {"context": "{n"}}, {"view": {"visual": ["n"]}}, {"updatedAt": 1},
        ):
            with self.subTest(bad=bad):
                self.reject(focus=True, note="Changed", **bad)

    def test_unusable_snapshot_cannot_be_overwritten(self):
        record = {"id": "a", "title": "A"}
        for snapshot in (
            {"version": True, "tasks": []}, {"version": 1, "tasks": [None]},
            {"version": 1, "tasks": [record, record]},
            {"version": 1, "tasks": [record], "featured": "missing"},
            {"version": 1, "tasks": [dict(record, parent="missing")]},
            {"version": 1, "tasks": [dict(record, metrics={"invalid": False})]},
        ):
            with self.subTest(snapshot=snapshot):
                self.path.write_text(json.dumps(snapshot), encoding="utf-8")
                self.reject(title="New")

    def test_at_task_limit_only_existing_tasks_can_change(self):
        tasks = [{"id": str(i), "title": "Task"} for i in range(100)]
        self.path.write_text(json.dumps({"version": 1, "tasks": tasks}), encoding="utf-8")
        self.reject(title="New")
        report("99", file=self.path, status="complete")
        stored = self.read()["tasks"]
        self.assertEqual(len(stored), 100)
        self.assertEqual(stored[-1]["status"], "complete")

    def test_input_and_output_limits_count_utf8_bytes(self):
        config = self.path.parent / "config.json"
        data = '{"title":"Поиск"}'.encode().ljust(LIMIT)
        config.write_bytes(data)
        self.cli("--json", "@config.json")
        original = self.path.read_bytes()
        config.write_bytes(data + b" ")
        self.cli("--json", "@config.json", "--focus", code=2)
        self.assertEqual(self.path.read_bytes(), original)
        # Each step fits its character limit. The snapshot exceeds the byte limit.
        steps = ["🌐" * 60] * 32
        tasks = [{"id": str(i), "title": "Task", "steps": steps} for i in range(68)]
        self.path.write_bytes(json.dumps({"version": 1, "tasks": tasks}, ensure_ascii=False).encode())
        self.assertGreater(self.path.stat().st_size, LIMIT)
        self.reject(title="New")
        compact = json.dumps({"version": 1, "tasks": tasks[:-1]}, ensure_ascii=False, separators=(",", ":"))
        self.path.write_bytes(compact.encode())
        self.assertLess(self.path.stat().st_size, LIMIT)
        self.publish(title="Small")
        self.reject(steps=steps)

    def test_stream_controls_apply_to_first_successful_line_only(self):
        self.publish(title="Run", percent=20)
        lines = [b"", b'{"focus":false}', b'{"id":"other"}', b'{"value":100,"percent":101}',
                 b'{"value":0}', b'{"note":"\xff"}', b'{"value":1,"eta":12}']
        result = self.cli("--stream", "--replace", "--focus", "--clear-eta",
                          data=b"\n".join(lines), code=2)
        for n in (2, 3, 4, 6):
            self.assertIn(f"Line {n}:".encode(), result.stderr)
        snapshot = self.read()
        self.assertEqual(snapshot["featured"], "job")
        task, = snapshot["tasks"]
        self.assertEqual(task["id"], "job")
        self.assertEqual(task["history"], [0, 1])
        self.assertEqual(task["eta"], 12)
        self.assertNotIn("percent", task)
        self.assertEqual(task.get("status", "running"), "running")

    def test_failed_replace_leaves_no_temporary_snapshot(self):
        self.publish(title="Run")
        original = self.path.read_bytes()
        paths = set(self.path.parent.iterdir())
        with patch("progress.os.replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.publish(focus=True, metrics={"n": 3})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(set(self.path.parent.iterdir()), paths)
        self.assertEqual(self.publish(current=1)["current"], 1)

    def test_concurrent_samples_share_one_history(self):
        self.publish(title="Run", metrics={"n": {"label": "Events", "value": 0}})
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda i: self.publish(metrics={"n": i}), range(1, 7)))
        self.assertCountEqual([len(task["metrics"]["n"]["history"]) for task in results], range(2, 8))
        task, = self.read()["tasks"]
        self.assertEqual(task["metrics"]["n"]["label"], "Events")
        self.assertCountEqual(task["metrics"]["n"]["history"], range(7))
