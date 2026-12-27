import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from progress import merge_task, report, resolve_view, save
from terminal import Monitor
from terminal_view import ICONS, Reading, bar, render, trace, width


ROOT = Path(__file__).resolve().parents[1]


def reading(**fields):
    return Reading({"id": "job", "title": "Job", **fields}, now=100)


class TerminalView(unittest.TestCase):
    def test_preset_contract_shared_with_gallery(self):
        examples = json.loads((ROOT / "tests/presets.json").read_text(encoding="utf-8"))
        base = {"id": "test", "title": "Test"}
        for case in examples["cases"]:
            with self.subTest(case=case):
                task = merge_task(base, case["fields"])
                view, metrics, _ = resolve_view(task)
                item = Reading(task, now=100)
                self.assertEqual(item.primary or item.state, case["headline"])
                self.assertEqual((item.secondary, item.context), (case["secondary"], case["context"]))
                self.assertEqual((item.icon, item.accent), (ICONS[case["icon"]], case["accent"]))
                visual = case["visual"]
                self.assertEqual(view["visual"], visual)
                self.assertEqual(item.show_steps, visual == "steps")
                self.assertEqual(item.series, metrics.get(visual, {}).get("history", []))
        for fields in examples["invalid"]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                merge_task(base, fields)

    def test_legacy_displays_keep_auxiliary_series(self):
        for mode, headline in [("count", "4"), ("steps", "Stage 1 of 2"), ("progress", "8")]:
            with self.subTest(mode=mode):
                item = reading(display=mode, current=4, steps=["Read", "Write"], history=[6, 8])
                self.assertEqual(item.primary, headline)
                self.assertEqual(item.series, [6, 8])

    def test_gallery_widget_uses_three_independent_measurements(self):
        task = reading(**json.loads((ROOT / "examples/scan.json").read_text(encoding="utf-8")))
        self.assertEqual((task.primary, task.caption, task.secondary), ("7", "Ошибок", "142.0 файл/с"))
        self.assertEqual(task.context, "Проверено 3,200 из 10,000")
        self.assertEqual(task.series[-2:], [150, 142])
        self.assertEqual(bar(task, 25), "█" * 8 + "░" * 17)
        chart = list(trace(task, 25, 3))
        self.assertTrue(any("⠀" < line[7] <= "⣿" for line in chart))
        self.assertTrue(all(set(line[8:]) <= {" ", "·"} for line in chart))

    def test_unknown_progress_and_missing_samples(self):
        task = reading(steps=["Read", "Write"], step=2, note="Leave {title}",
                       metrics={"rate": {"label": "FPS"}}, view={"main": "rate", "visual": "steps",
                       "context": "{stage} {step}/{steps} {percent}", "secondary": "{note}"})
        self.assertEqual((task.primary, task.series, task.percent), ("—", [], ""))
        self.assertEqual(task.context, "Write 2/2 —")
        self.assertEqual(task.secondary, "Leave {title}")
        self.assertTrue(task.show_steps)
        self.assertNotEqual(bar(task, 20, 1), bar(task, 20, 5))
        paused = reading(status="paused", eta=10)
        self.assertEqual(bar(paused, 20, 1), bar(paused, 20, 5))
        self.assertFalse(paused.time)

    def test_modes_states_and_time(self):
        for fields, result in [
            (dict(display="count", current=12345, unit="files"), ("12,345", "files", "")),
            (dict(value=42, metricUnit="MB/s", percent=17), ("17%", "", "42 MB/s")),
            (dict(display="steps", steps=["Build", "Test"]), ("Stage 1 of 2", "", "Build")),
            (dict(display="loss", history=[.4, .2], current=1, total=3), ("33%", "", "Loss 0.2")),
            (dict(display="metric", label="Power", metricUnit="W", value=0), ("0", "Power W", "")),
            (dict(display="progress", percent=99.99), ("99%", "", "")),
        ]:
            with self.subTest(fields=fields):
                task = reading(**fields)
                self.assertEqual((task.primary, task.caption, task.secondary), result)
        self.assertEqual(reading(current=3, total=3).status, "complete")
        self.assertEqual(reading(status="complete", percent=23).percent, "100%")
        self.assertEqual(reading(eta=65, elapsed=20).time, "~1m 05s left")
        self.assertEqual(reading(startedAt=90, view={"time": "elapsed"}).time, "10s elapsed")
        self.assertEqual(reading(eta=5, view={"time": "none"}).time, "")
        self.assertEqual(reading(status="failed", staleAfter=1, updatedAt=1).state, "Failed")

    def test_control_sequences_are_inert_and_frames_fit_small_windows(self):
        text = "数据\n\x1b]0;title\x07\x9b2J\r"
        task = reading(title=text * 3, note=text, metrics={"test": {"label": text, "value": 7}},
                       view={"main": "test", "secondary": text, "context": text})
        for columns, rows in [(1, 1), (12, 4), (32, 12), (44, 16), (90, 24), (160, 40)]:
            lines = render([task, reading(id="other")], "job", columns, rows, source=text)
            self.assertLessEqual(len(lines), rows)
            for line in lines:
                self.assertLessEqual(width(line), columns)
                self.assertTrue(line.isprintable())
                self.assertNotIn("\x1b", line)

    def test_compact_header_and_stage_numbers(self):
        customized = reading(preset="loss", metrics={"loss": .204}, percent=45, view={"main": "loss"})
        tiny = render([customized], "job", 32, 3, source="test")
        self.assertIn("0.204 Loss", tiny[0])
        narrow = render([customized, reading(id="other")], "other", 32, 20, source="test")
        self.assertIn("0.204 Loss", "\n".join(narrow))
        task = reading(title="Index the entire project", shortTitle="Index", note="Searching")
        small = "\n".join(render([task], "job", 24, 10, source="test"))
        self.assertIn("Index ", small)
        self.assertNotIn("entire", small)
        self.assertEqual(small.count("Running"), 1)
        self.assertIn("Searching", small)
        task = reading(steps=["Compile", "Link", "Sign"], step=2)
        large = "\n".join(render([task], "job", 80, 24, source="test"))
        self.assertIn("◆ Link", large)
        self.assertIn("✓ Compile", large)
        self.assertIn("○ Sign", large)
        self.assertNotIn("%", large)


class TerminalMonitor(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / ".progress.json"
        home = patch.object(Path, "home", return_value=self.file.parent)
        home.start()
        self.addCleanup(home.stop)
        self.monitor = Monitor(self.file)

    def test_close_only_finished_and_keep_snapshot_intact(self):
        report("a", file=self.file, title="First", current=1, total=1, focus=True)
        report("b", file=self.file, title="Second", status="failed")
        before = self.file.read_bytes()
        m = self.monitor
        m.refresh(100, 0)
        self.assertTrue(m.tasks[0].closable)
        m.select(1)
        self.assertEqual(m.selected, "b")
        m.close_selected()
        self.assertIsNone(m.pinned)
        self.assertEqual(m.selected, "a")
        m.refresh(101, 1)
        self.assertEqual([t.id for t in m.tasks], ["a"])
        m.close_selected()
        m.close_selected()
        self.assertIsNone(m.selected)
        self.assertIn("Waiting for new", "\n".join(m.frame(80, 24)))
        self.assertEqual(self.file.read_bytes(), before)
        reopened = Monitor(self.file)
        reopened.refresh(102, 0)
        self.assertEqual(reopened.tasks, [])
        report("a", file=self.file, status="running", current=0)
        reopened.refresh(103, 1)
        self.assertEqual(reopened.selected, "a")
        report("a", file=self.file, status="complete", current=1)
        reopened.refresh(104, 2)
        self.assertEqual(reopened.selected, "a")

    def test_close_parent_keeps_live_children_and_does_not_close_unfinished_jobs(self):
        report("parent", file=self.file, title="Group", status="complete", focus=True)
        report("child", file=self.file, title="Check", parent="parent", status="running", percent=100)
        m = self.monitor
        m.refresh(100, 0)
        m.close_selected()
        for state in ("running", "paused", "stale", "waiting"):
            report("child", file=self.file, status=state)
            m.refresh(101, 1)
            self.assertFalse(m.tasks[0].closable)
            m.close_selected()
            self.assertEqual(m.selected, "child")
            self.assertIsNone(m.tasks[0].parent)
        self.assertEqual(json.loads(self.file.read_bytes())["tasks"][1]["parent"], "parent")

    def test_untimed_closures_expire_and_demo_is_isolated(self):
        task = {"id": "job", "title": "Scan", "percent": 100}
        m = self.monitor
        for i, percent in enumerate((100, 100, 50, 100)):
            task["percent"] = percent
            self.file.write_text(json.dumps({"version": 1, "tasks": [task]}))
            m.refresh(100 + i, i)
            if i == 0:
                m.close_selected()
            self.assertEqual(m.selected, None if i < 2 else "job")
        demo = Monitor(None)
        demo.refresh(0, 0)
        demo.select(-1)
        self.assertEqual(demo.selected, "archive")
        demo.close_selected()
        demo.refresh(1, 1)
        self.assertNotIn("archive", [t.id for t in demo.tasks])
        self.assertFalse(m.preferences.exists())

    def test_follow_featured_until_user_selects_and_handle_removal(self):
        report("a", file=self.file, title="Project")
        report("b", file=self.file, title="Archive", focus=True)
        report("c", file=self.file, parent="a", title="Compile")
        m = self.monitor
        m.refresh(100, 0)
        self.assertEqual([t.id for t in m.tasks], ["a", "c", "b"])
        self.assertEqual(m.selected, "b")
        m.select(-1)
        report("a", file=self.file, focus=True)
        m.refresh(101, 1)
        self.assertEqual(m.selected, "c")
        m.select(0)
        self.assertEqual(m.selected, "a")
        m.select(1)
        # Windows disallows truncating a Hidden file. Replace it as a producer would.
        save(self.file, {"version": 1, "tasks": [{"id": "d", "title": "Next"}]})
        m.refresh(102, 2)
        self.assertEqual(m.selected, "d")
        self.assertIsNone(m.pinned)

    def test_wait_expire_retain_and_recover_without_writing(self):
        m = self.monitor
        m.refresh(100, 0)
        self.assertFalse(self.file.exists())
        self.assertIn("Waiting", "\n".join(m.frame(80, 24)))
        self.file.write_text('{"version":1,"tasks":[{"id":"x","title":"Count","current":0,"staleAfter":5}]}')
        m.refresh(101, 1)
        self.assertEqual(m.tasks[0].status, "running")
        m.refresh(106, 6)
        self.assertEqual(m.tasks[0].status, "stale")
        self.file.write_bytes(b"{")
        m.refresh(107, 7)
        self.assertTrue(m.warning)
        self.assertEqual(m.tasks[0].primary, "0")
        self.file.unlink()
        m.refresh(108, 8)
        self.assertTrue(m.warning)
        report("x", file=self.file, title="Count", current=1)
        m.refresh(109, 9)
        self.assertFalse(m.warning)
        self.assertEqual(m.tasks[0].primary, "1")

    def test_cached_data_keeps_ticking_and_detects_replacement(self):
        task = {"id": "scan", "title": "Scan", "eta": 3, "etaSetAt": 100, "staleAfter": 6}
        self.file.write_text(json.dumps({"version": 1, "tasks": [task]}))
        m = self.monitor
        m.refresh(100, 0)
        first = m.tasks[0]
        with patch("terminal.load_snapshot", side_effect=AssertionError), patch("terminal.processes") as build:
            self.assertFalse(m.refresh(100.5, 0))
            self.assertFalse(m.refresh(101, 1))
            self.assertEqual(first.time, "~2s left")
            self.assertIs(m.tasks[0], first)
            m.refresh(103, 3)
            self.assertTrue(first.overdue)
            self.assertEqual(first.accent, "orange")
            m.refresh(106, 6)
            self.assertEqual(first.status, "stale")
            self.assertFalse(first.overdue)
            build.assert_not_called()
        report("scan", file=self.file, title="Back", status="running", percent=30)
        m.refresh(107, 7)
        self.assertEqual(m.tasks[0].title, "Back")

    def test_cli_pipe_plain_text_path_precedence_and_isolated_demo(self):
        report("x", file=self.file, title="Проверка", percent=63)
        before = self.file.read_bytes()

        def run(*args, expected=0):
            result = subprocess.run([sys.executable, "-B", str(ROOT / "terminal.py"), *args],
                                    cwd=self.file.parent, env=dict(os.environ, PROGRESS_FILE=str(self.file)),
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertNotIn(b"\x1b", result.stdout)
            return result.stdout.decode("utf-8")

        self.assertIn("Проверка", run())
        self.assertIn("63%", run("--once"))
        self.assertIn("Simulation", run("--demo"))
        self.assertEqual(self.file.read_bytes(), before)
        broken = self.file.parent / "other.json"
        broken.write_bytes(b"{}")
        self.assertIn("Cannot read", run("--file", str(broken), expected=2))
