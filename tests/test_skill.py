"""Exercise the standalone skill from an unrelated working directory."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
TRACK = ROOT / "skills" / "the-progress-bar" / "scripts" / "track.py"


class ProgressSkill(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name) / "user home"
        self.work = Path(temp.name) / "project"
        self.work.mkdir()
        skill = home / "my tools" / "the-progress-bar"
        shutil.copytree(TRACK.parents[1], skill)
        self.script = skill / "scripts" / "track.py"
        self.store = home / ".the-progress-bar"
        self.env = dict(HOME=str(home), USERPROFILE=str(home), PROGRESS_FILE=str(self.work / "local.json"))

    def track(self, *args):
        result = subprocess.run([sys.executable, "-B", str(self.script), *args], cwd=self.work,
                                env={**os.environ, **self.env}, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_local_setup_publish_and_watch_leave_worktree_untouched(self):
        self.track("--setup", "--from-dir", str(ROOT))
        self.track("test", "--title", "Test run", "--current", "2", "--total", "5")
        # A second setup must reuse the installation even if the source is gone.
        self.track("--setup", "--from-dir", str(self.work / "missing"))
        self.track("test", "--current", "3")
        self.assertIn(b"60%", self.track("--watch", "--once"))
        self.track("test", "--status", "complete")
        task, = json.loads((self.store / "progress.json").read_bytes())["tasks"]
        self.assertEqual((task["title"], task["current"], task["status"]), ("Test run", 3, "complete"))
        self.assertTrue((self.store / "progress.json.lock").exists())
        self.assertEqual(list(self.work.iterdir()), [])

    def test_python_tool_without_shell_shares_state_with_cli(self):
        with patch.dict(os.environ, self.env), redirect_stdout(StringIO()), patch("subprocess.Popen") as spawn:
            tracker = runpy.run_path(str(self.script))
            tracker["setup"](["--from-dir", str(ROOT)])
            tracker["setup"]()
            report = tracker["report"]
            report("tests", title="Tests", display="progress", current=4, total=20)
            report("tests", current=11)
            spawn.assert_not_called()
        self.assertIn(b"55%", self.track("--watch", "--once"))
        self.track("tests", "--current", "20", "--status", "complete")
        task, = json.loads((self.store / "progress.json").read_bytes())["tasks"]
        self.assertEqual((task["title"], task["status"]), ("Tests", "complete"))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_run_preserves_child_arguments_and_reports_early_completion(self):
        self.track("--setup", "--from-dir", str(ROOT))
        output = self.track("test", "--title", "Test run", "--eta", "120",
                            "--run", sys.executable, "-c", "import sys; print(sys.argv[1:])",
                            "--file", "child argument")
        self.assertEqual(output.strip(), b"['--file', 'child argument']")
        task, = json.loads((self.store / "progress.json").read_bytes())["tasks"]
        self.assertEqual(task["status"], "complete")
        self.assertNotIn("etaSetAt", task)
        self.assertNotIn("child argument", str(task))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_installed_preset_can_be_customized_across_cli_and_python(self):
        self.track("--setup", "--from-dir", str(ROOT))
        self.track("train", "--title", "Training", "--preset", "loss", "--current", "9", "--total", "20",
                   "--set", "loss=0.204")
        self.assertIn(b"Loss 0.204", self.track("--watch", "--once"))
        with patch.dict(os.environ, self.env):
            report = runpy.run_path(str(self.script))["report"]
            report("train", view={"main": "loss", "visual": "validation"},
                   metrics={"loss": .192, "validation": .237})
        self.track("train", "--secondary", "Validation {validation}")
        frame = self.track("--watch", "--once")
        for value in (b"0.192 Loss", b"Validation 0.237", b"45%"):
            self.assertIn(value, frame)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_archive_install_is_all_or_nothing_and_only_keeps_program_files(self):
        def archive(names):
            data = BytesIO()
            with zipfile.ZipFile(data, "w") as package:
                for name in names:
                    package.writestr("the-progress-bar-v1/" + name, name)
            data.seek(0)
            return data

        wanted = {"progress.py", "index.html", "terminal.py", "terminal_view.py"}
        app = self.store / "app"
        with patch.dict(os.environ, self.env), patch("urllib.request.urlopen") as request, redirect_stdout(StringIO()):
            setup = runpy.run_path(str(self.script))["setup"]
            request.return_value = archive(["progress.py"])
            with self.assertRaises(ValueError):
                setup(["--repo", "sample/the-progress-bar", "--ref", "v1"])
            request.assert_called_once_with("https://codeload.github.com/sample/the-progress-bar/zip/v1", timeout=30)
            self.assertFalse(app.exists())
            request.reset_mock()
            request.return_value = archive(wanted | {"progress.json", "../../other", "tests/progress.py"})
            setup()
            request.assert_called_once_with("https://codeload.github.com/4To4ka/the-progress-bar/zip/main", timeout=30)
            request.reset_mock()
            setup([])
            request.assert_not_called()
        self.assertEqual({p.name for p in app.iterdir()}, wanted)
        self.assertEqual((app / "progress.py").read_bytes(), b"progress.py")
        self.assertEqual(list(self.store.iterdir()), [app])
