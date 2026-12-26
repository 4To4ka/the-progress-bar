"""Interactive tests with Textual's virtual screen and Pilot."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from progress import report
from terminal import Monitor

try:
    from terminal_tui import ProgressApp, trace
except ModuleNotFoundError as error:
    if error.name not in {"rich", "textual"}:
        raise
    raise unittest.SkipTest("Install requirements-tui.txt to test the interactive terminal") from error


class Dashboard(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.file = home / "tasks.json"
        mock = patch.object(Path, "home", return_value=home)
        mock.start()
        self.addCleanup(mock.stop)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("NO_COLOR", None)

    async def test_demo_keyboard_click_close_and_quit(self):
        app = ProgressApp(Monitor(None))
        async with app.run_test(size=(80, 24)) as pilot:
            self.assertEqual(app.current.id, "download")
            self.assertEqual(app.headline.size.height, 3)
            self.assertIn("42 MB/s", app.headline.content.plain)
            self.assertEqual(app.history.size.height, 3)
            self.assertFalse(app.check_action("close", ()))
            await pilot.press("down", "x")
            self.assertEqual(app.current.id, "train")
            await pilot.press("j")
            self.assertIn("◆ Compile", app.steps.content.plain)
            await pilot.press("k", "a")
            self.assertEqual(app.current.id, "download")
            self.assertIsNone(app.monitor.pinned)
            await pilot.click(app.processes, offset=(1, 3))
            self.assertEqual(app.current.id, "agent")
            await pilot.press("a", "up")
            self.assertTrue(app.check_action("close", ()))
            self.assertEqual(app.current.id, "archive")
            await pilot.press("x")
            self.assertNotIn("archive", [t.id for t in app.monitor.tasks])
            await pilot.press("q")
        self.assertFalse(self.file.exists())

    async def test_resize_literal_text_and_scroll(self):
        title = "[red]数据\x1b]0;title\x07\ncheck"
        self.file.write_text(json.dumps({"version": 1, "tasks": [
            {"id": f"j{i}", "title": title, "percent": i} for i in range(40)
        ]}))
        app = ProgressApp(Monitor(self.file))
        async with app.run_test(size=(80, 24)) as pilot:
            self.assertIn("[red]", app.status.content.plain)
            self.assertNotIn("\x1b", app.status.content.plain)
            await pilot.press("up")
            await pilot.pause()
            self.assertGreater(app.processes.scroll_offset.y, 0)
            top = app.processes.scroll_offset.y
            await pilot.click(app.processes, offset=(1, 0))
            self.assertEqual(app.current.id, f"j{top}")
            for size in [(1, 1), (12, 4), (32, 12), (44, 16), (90, 24), (160, 40)]:
                await pilot.resize_terminal(*size)
                await pilot.pause()
                self.assertLessEqual(app.panel.size.width, min(100, size[0]))
                self.assertLessEqual(app.panel.size.height, size[1])
                self.assertLessEqual(app.meter.region.right, size[0])
                self.assertLessEqual(app.footer.region.bottom, size[1])
            self.assertEqual(app.current.id, f"j{top}")

    async def test_chart_cache_timers_and_recovery(self):
        def sample(value):
            report("job", file=self.file, title="Measured", preset="speed", percent=40,
                   metrics={"speed": value}, eta=20)
        sample(42)
        sample(50)
        monitor = Monitor(self.file)
        app = ProgressApp(monitor)
        with patch("terminal_tui.trace", wraps=trace) as draw:
            async with app.run_test(size=(80, 24)) as pilot:
                self.assertTrue(app.history.display)
                draw.reset_mock()
                app.poll_snapshot()
                app.animate_progress()
                end = monitor.snapshot["tasks"][0]["etaSetAt"] + 20
                with patch("terminal_tui.time", return_value=end - 1), patch.object(app, "sync") as sync:
                    app.poll_snapshot()
                    self.assertIn("~1s left", app.details.content.plain)
                    sync.assert_not_called()
                draw.assert_not_called()
                with patch("terminal_tui.time", return_value=end + 1):
                    app.poll_snapshot()
                    self.assertIn("ETA passed", app.details.content.plain)
                sample(55)
                app.poll_snapshot()
                draw.reset_mock()
                await pilot.resize_terminal(92, 24)
                await pilot.pause()
                self.assertTrue(draw.called)
                self.file.write_bytes(b"{")
                app.poll_snapshot()
                self.assertIn("last valid data", app.warning.content.plain)
                self.assertEqual(app.current.series[-1], 55)
                self.file.unlink()
                sample(77)
                app.poll_snapshot()
                self.assertFalse(app.warning.display)
                self.assertEqual(app.current.series[-1], 77)

    async def test_empty_to_finished_and_mono(self):
        os.environ["NO_COLOR"] = "1"
        app = ProgressApp(Monitor(self.file))
        async with app.run_test() as pilot:
            self.assertIn("Waiting", app.status.content.plain)
            report("a", file=self.file, title="Done", percent=100, status="complete")
            before = self.file.read_bytes()
            app.poll_snapshot()
            await pilot.pause()
            self.assertEqual(app.headline.size.height, 1)
            await pilot.press("x")
            self.assertIn("Waiting for new", app.status.content.plain)
            self.assertEqual(self.file.read_bytes(), before)
            report("b", file=self.file, title="Next")
            app.poll_snapshot()
            self.assertEqual(app.current.id, "b")
