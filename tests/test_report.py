import concurrent.futures
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from progress import report

ROOT = Path(__file__).resolve().parents[1]
SCAN = {
    "title": "Проверка датасета", "current": 3200, "total": 10000,
    "metrics": {"errors": {"label": "Ошибок", "value": 7},
                "rate": {"label": "Темп", "value": 142, "unit": "файл/с", "precision": 1}},
    "view": {"main": "errors", "visual": "rate", "secondary": "{rate} файл/с",
             "context": "Проверено {current} из {total}", "accent": "mint", "icon": "index"}
}


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / ".progress.json"

    def run_cli(self, *args, data="", code=0, env=""):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "progress.py"), "scan", *args],
                                input=data.encode(), capture_output=True, timeout=20, cwd=self.root,
                                env=dict(os.environ, PROGRESS_FILE=str(env)))
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def read(self):
        return json.loads(self.file.read_bytes())["tasks"][0]

    def test_dotfiles_and_path_priority(self):
        for i in range(2):
            self.run_cli("--title", "Files", "--current", str(i))
            self.assertEqual(self.read()["current"], i)
            for path in (self.file, self.root / ".progress.json.lock"):
                self.assertTrue(path.is_file())
                if os.name == "nt":
                    self.assertTrue(path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
        self.assertFalse((self.root / "progress.json").exists())
        shared = self.root / "shared.json"
        self.run_cli("--title", "Shared", env=shared)
        with patch.dict(os.environ, PROGRESS_FILE=str(shared)):
            self.assertEqual(report("scan", current=1)["title"], "Shared")
        self.run_cli("--file", str(self.file), "--current", "4", env=shared)
        self.assertEqual(self.read()["current"], 4)
        self.assertEqual(json.loads(shared.read_bytes())["tasks"][0]["current"], 1)

    def test_all_inputs(self):
        (self.root / "scan.json").write_text(json.dumps(SCAN, ensure_ascii=False), encoding="utf-8")
        self.run_cli("--json", "@scan.json", "--focus", "--stale-after", "20")
        self.run_cli("--current", "3400", "--set", "errors=8", "rate=151")
        self.run_cli("--stream", data='{"metrics":{"rate":148}}\n{"current":3800}\n')
        task = report("scan", file=self.file, metrics={"rate": 150.25})
        self.assertEqual(task, self.read())
        self.assertEqual(task["current"], 3800)
        self.assertEqual(task["metrics"]["rate"]["history"], [142, 151, 148, 150.25])
        self.assertEqual(task["metrics"]["errors"]["history"], [7, 8])
        self.assertEqual(task["view"], SCAN["view"])
        self.assertEqual(task["staleAfter"], 20)
        self.assertNotEqual(task.get("status"), "complete")

    def test_documented_example_and_cli_overrides(self):
        self.run_cli("--json", "@" + str(ROOT / "examples" / "scan.json"), "--focus")
        task = self.read()
        self.assertEqual(task["metrics"]["rate"]["value"], 142)
        self.assertEqual(task["metrics"]["errors"]["value"], 7)
        self.assertEqual(task["view"]["main"], "errors")
        self.assertEqual(task["view"]["visual"], "rate")
        self.run_cli("--json", '{"metrics":{"rate":{"label":"Rate","value":150}},"current":3300}',
                     "--current", "3400", "--set", "errors=8", "--set", "rate=151")
        updated = self.read()
        self.assertEqual(updated["current"], 3400)
        self.assertEqual(updated["metrics"]["rate"]["label"], "Rate")
        self.assertEqual(updated["metrics"]["rate"]["history"][-2:], [142, 151])
        self.assertEqual(updated["metrics"]["errors"]["history"], [7, 8])

    def test_preset_file_and_view_flags_merge_in_one_update(self):
        config = "@" + str(ROOT / "examples" / "training.json")
        self.run_cli("--title", "Train", "--json", config, "--current", "9", "--total", "20",
                     "--main", "percent", "--secondary", "Loss {loss}", "--time", "elapsed",
                     "--icon", "camera", "--accent", "gray", "--set", "loss=0.204")
        task = self.read()
        self.assertEqual(task["preset"], "loss")
        self.assertEqual(task["view"], dict(main="percent", visual="validation", secondary="Loss {loss}",
                                           context="Epoch {current} of {total}", time="elapsed",
                                           icon="camera", accent="gray"))
        self.assertNotIn("value", task["metrics"]["validation"])
        self.run_cli("--preset", "loss", "--main", "validation", "--visual", "loss", "--context", "{unit}",
                     "--set", "loss=0.192", "validation=0.237")
        task = self.read()
        self.assertEqual(task["metrics"]["loss"]["history"], [.204, .192])
        self.assertEqual(task["metrics"]["validation"]["precision"], 3)
        self.assertEqual(task["view"]["main"], "validation")
        self.assertEqual(task["view"]["visual"], "loss")
        self.assertEqual(task["view"]["context"], "{unit}")
        self.assertEqual(task["view"]["secondary"], "Loss {loss}")

    def test_switching_presets_keeps_observations_and_clock(self):
        initial = report("scan", file=self.file, title="Scan", preset="loss", current=2, total=10,
                         metrics={"loss": .4}, view={"icon": "active", "main": "loss"}, eta=50)
        self.run_cli("--stream", data='{"metrics":{"loss":0.3}}\n'
                                      '{"preset":"speed","metrics":{"speed":15},"view":{"time":"none"}}\n')
        task = self.read()
        self.assertEqual(task["view"], {"time": "none"})
        self.assertEqual(task["preset"], "speed")
        self.assertEqual(task["metrics"]["loss"]["history"], [.4, .3])
        self.assertEqual(task["metrics"]["speed"], {"value": 15, "history": [15]})
        self.run_cli("--preset", "loss")
        again = self.read()
        self.assertNotIn("view", again)
        self.assertEqual(again["metrics"], task["metrics"])
        for field in ("current", "total", "startedAt", "eta", "etaSetAt"):
            self.assertEqual(again[field], initial[field])
        self.run_cli("--replace", "--preset", "progress")
        for field in ("metrics", "eta", "view", "current"):
            self.assertNotIn(field, self.read())

    def test_legacy_and_preset_selectors_are_exclusive_per_update(self):
        self.run_cli("--title", "Task", "--display", "metric", "--value", "1")
        self.run_cli("--preset", "loss", "--main", "value")
        self.assertNotIn("display", self.read())
        original = self.file.read_bytes()
        for flags in [
            ("--display", "metric", "--preset", "loss"),
            ("--json", '{"display":"metric"}', "--preset", "loss"),
            ("--preset", "speed", "--set", "speed=-1"),
            ("--json", '{"view":null}', "--icon", "camera"),
            ("--visual", "missing"), ("--main", "absent"), ("--secondary", "{bad}"),
        ]:
            self.run_cli(*flags, code=2)
            self.assertEqual(self.file.read_bytes(), original)
        self.run_cli("--display", "metric", "--value", "2")
        self.assertNotIn("preset", self.read())
        self.assertNotIn("view", self.read())
        self.assertEqual(self.read()["history"], [1, 2])

    def test_view_flags_work_without_a_preset(self):
        self.run_cli("--title", "Check", "--main", "errors", "--visual", "rate",
                     "--set", "errors=3", "rate=4")
        self.run_cli("--current", "2", "--total", "5", "--set", "rate=5")
        task = self.read()
        self.assertNotIn("preset", task)
        self.assertEqual(task["view"], {"main": "errors", "visual": "rate"})
        self.assertEqual(task["metrics"]["rate"]["history"], [4, 5])

    def test_stream_line_limit_recovers_at_next_newline(self):
        limit = 512 * 1024
        data = ('{"current":1}'.ljust(limit) + '\r\n' +
                '{"current":2}'.ljust(3 * limit) + '{"current":99}\n' +
                '{"metrics":{"ok":3}}')
        result = self.run_cli("--stream", "--title", "Stream", "--stale-after", "5", data=data, code=2)
        self.assertIn(b"Line 2:", result.stderr)
        self.assertNotIn(b"Line 1:", result.stderr)
        self.assertEqual(self.read()["current"], 1)
        self.assertEqual(self.read()["metrics"]["ok"]["history"], [3])

    def test_history_and_phase(self):
        report("scan", file=self.file, **SCAN)
        for i in range(95):
            report("scan", file=self.file, metrics={"rate": i})
        self.run_cli("--json", '{"view":{"main":"percent","time":"none"},"metrics":{"rate":{"label":"Rate"}}}')
        task = self.read()
        self.assertEqual(task["view"]["visual"], "rate")
        self.assertEqual(task["metrics"]["rate"]["history"], list(range(5, 95)))
        task = report("scan", file=self.file, metrics={"rate": {"unit": "MB/s", "value": 5}})
        self.assertEqual(task["metrics"]["rate"]["history"], [5])
        self.assertEqual(task["metrics"]["errors"]["history"], [7])
        task = report("scan", file=self.file, replace=True, steps=["Read", "Write"], view={"main": "stage"})
        self.assertNotIn("metrics", task)
        self.assertEqual(task["view"], {"main": "stage"})
        self.assertEqual(task["title"], SCAN["title"])

    def test_stream_errors_do_not_change_target_or_lose_valid_lines(self):
        bad = '{"file":"unwanted.json","title":"X"}\n{"metrics":{"n":false}}\nnot-json\n'
        result = self.run_cli("--stream", data='{"title":"Test","metrics":{"n":0}}\n' + bad +
                              '{"metrics":{"n":2}}\n', code=2)
        self.assertIn(b"Line 2:", result.stderr)
        self.assertFalse((self.root / "unwanted.json").exists())
        self.assertEqual(self.read()["metrics"]["n"]["history"], [0, 2])

    def test_bad_updates_are_atomic(self):
        report("scan", file=self.file, **SCAN)
        original = self.file.read_bytes()
        for bad in [{"metrics": {"current": 3}}, {"metrics": {"rate": {"precision": 7}}},
                    {"metrics": {"rate": float("nan")}}, {"view": {"visual": "missing"}},
                    {"view": {"icon": "xyz"}}, {"view": {"accent": "url()"}},
                    {"view": {"context": "{rate.__class__}"}}, {"view": {"main": "missing"}},
                    {"view": {"time": "clock"}}, {"current": True}, {"staleAfter": 0},
                    {"status": "invalid"}, {"metrics": {"rate": {"history": [0] * 91}}}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                report("scan", file=self.file, **bad)
            self.assertEqual(self.file.read_bytes(), original)

    def test_concurrent_sources(self):
        report("scan", file=self.file, **SCAN)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            cli = pool.submit(self.run_cli, "--set", "errors=9")
            stream = pool.submit(self.run_cli, "--stream", data='{"metrics":{"rate":321}}\n')
            api = pool.submit(report, "scan", file=self.file, current=4000)
            for job in (cli, stream, api):
                job.result()
        task = self.read()
        self.assertEqual(task["metrics"]["rate"]["history"], [142, 321])
        self.assertEqual(task["metrics"]["errors"]["history"], [7, 9])
        self.assertEqual(task["current"], 4000)
