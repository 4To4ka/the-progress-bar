import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ProjectSkills(unittest.TestCase):
    def test_pinned_sources(self):
        manifest = json.loads((ROOT / "skills.lock.json").read_text())
        folder = ROOT / ".agents" / "skills"
        found = {}
        for source in manifest["sources"].values():
            for path in source["paths"]:
                base = folder / Path(path).name
                self.assertFalse(base.is_symlink())
                for file in base.rglob("*"):
                    self.assertFalse(file.is_symlink())
                    if file.is_file():
                        self.assertTrue(file.suffix == ".md" or file.name == "LICENSE")
                        found[file.relative_to(folder).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
        self.assertEqual(found, manifest["sha256"])


class Reporter(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "progress.json"

    def send(self, *args, valid=True):
        result = subprocess.run([sys.executable, str(ROOT / "progress.py"), "--file", str(self.file), *args],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0 if valid else 2, result.stderr)
        if valid:
            return json.loads(self.file.read_bytes())

    def test_phase_transition(self):
        data = self.send("scan", "--title", "Поиск", "--display", "count", "--current", "42", "--focus")
        self.assertNotIn("total", data["tasks"][0])
        self.assertEqual(data["featured"], "scan")
        self.send("scan", "--replace", "--display", "speed", "--value", "3.5", "--eta", "18")
        data = self.send("scan", "--value", "5", "--clear-eta")
        self.assertEqual(data["tasks"][0]["history"], [3.5, 5])
        self.assertNotIn("eta", data["tasks"][0])
        data = self.send("scan", "--replace", "--display", "steps", "--steps", "Read", "Write", "--step", "2")
        task, = data["tasks"]
        self.assertNotIn("history", task)
        self.assertNotIn("percent", task)
        self.assertEqual(task["title"], "Поиск")
        self.assertEqual(task["step"], 2)

    def test_metric_and_child(self):
        self.send("project", "--title", "Run training")
        data = self.send("train", "--parent", "project", "--title", "Train model", "--short-title", "Training",
                         "--display", "loss", "--value", "0.204", "--current", "9", "--total", "20")
        self.assertEqual(data["tasks"][1]["parent"], "project")
        data = self.send("train", "--display", "metric", "--label", "Power", "--metric-unit", "W", "--value", "135")
        self.assertEqual(data["tasks"][1]["history"], [135])
        self.send("more", "--title", "Nested", "--parent", "train", valid=False)
        self.send("train", "--status", "complete")

    def test_rejects_bad_updates_without_overwriting(self):
        self.send("one", "--title", "Process", "--display", "progress", "--current", "3", "--total", "10")
        before = self.file.read_bytes()
        for flags in [("--percent", "101"), ("--current", "11"), ("--value", "NaN"),
                      ("--display", "loss"), ("--step", "2"), ("--parent", "one")]:
            self.send("one", *flags, valid=False)
            self.assertEqual(self.file.read_bytes(), before)
        self.file.write_bytes(b'{"unrelated":true}')
        self.send("two", "--title", "Unrelated", valid=False)
        self.assertEqual(self.file.read_bytes(), b'{"unrelated":true}')

    def test_concurrent_updates(self):
        def publish(i):
            self.send(str(i), "--title", "task "+str(i), "--current", str(i))
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(publish, range(10)))
        tasks = json.loads(self.file.read_bytes())["tasks"]
        self.assertEqual({t["id"] for t in tasks}, {str(i) for i in range(10)})


if __name__ == "__main__":
    unittest.main()
