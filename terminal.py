#!/usr/bin/env python3
"""Watch the same local progress file as the gallery, directly in a terminal."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time

from progress import load_snapshot, locked, progress_path, save
from terminal_view import processes, render


def demo(seconds):
    """A looping in-memory example. Never open the user's progress file."""
    t = int(seconds) % 80
    rates = [round(42 + 7 * math.sin(i / 4) + 4 * math.sin(i * 1.7)) for i in range(t - 44, t + 1)]
    losses = [round(.9 * math.exp(-i / 22) + .056, 3) for i in range(41 + t // 3)]
    return {"version": 1, "tasks": [
        dict(id="download", title="Download Llama 3.1", preset="speed", current=round(8.2 + t * .042, 2),
             total=12, unit="GB", metrics={"speed": {"unit": "MB/s", "history": rates}}, eta=91 - t),
        dict(id="train", title="Train image classifier", preset="loss", metrics={"loss": {"history": losses}},
             current=9 + t // 30, total=20, unit="epochs", eta=1380 - t),
        dict(id="build", title="Compile desktop app", steps=["Configure", "Compile", "Link"],
             step=2 if t < 45 else 3, percent=81 + t / 5, eta=95 - t, view={"accent": "orange", "icon": "build"}),
        dict(id="agent", title="Implement authentication", steps=["Analyze", "Code", "Test", "Review", "Finish"],
             step=3, percent=62 + t / 10, eta=243 - t),
        dict(id="tests", parent="agent", title="Unit tests", current=124 + t // 2, total=180, unit="tests",
             view={"accent": "mint", "icon": "unit"}),
        dict(id="index", title="Index project files", current=12842 + t * 69, unit="files", elapsed=34 + t),
        dict(id="archive", title="Package release assets", status="complete", elapsed=137),
    ]}


class Monitor:
    def __init__(self, path, *, managed=False):
        self.path = path
        self.managed = managed
        self.snapshot = {"tasks": []}
        self.received = 0
        self._signature = None
        self.warning = ""
        self.pinned = None
        self.tasks = []
        self.closed_here = {}
        self.preference_warning = ""
        self.preferences = Path.home() / ".the-progress-bar" / "closed.json" if path is not None else None
        self.closed = set(self._saved_keys()) if self.preferences else set()

    def _saved_keys(self):
        try:
            keys = json.loads(self.preferences.read_text(encoding="utf-8"))
            if isinstance(keys, list):
                return [key for key in keys[-500:] if isinstance(key, str)]
        except (OSError, ValueError, RecursionError):
            pass
        return []

    def _key(self, task):
        # Keep paths and task names out of the viewer's preferences.
        source = os.path.abspath(self.path) if self.path is not None else None
        run = (source, task.id, task.timestamp, task.status)
        return hashlib.sha256(json.dumps(run).encode()).hexdigest()

    @property
    def selected(self):
        if self.tasks:
            featured = self.snapshot.get("featured")
            return self.pinned or next((t.id for t in self.tasks if t.id == featured), self.tasks[0].id)

    def _read(self, seconds):
        if self.path is None:
            return demo(seconds)
        if self.managed and self.path.name == "progress.json":
            # A pre-upgrade writer may still own progress.json. Switch when
            # the installed CLI publishes its first separate export.
            alternate = self.path.with_name("progress.managed.json")
            if alternate.exists() and self.path.with_suffix(".db").exists():
                self.path = alternate
                self._signature = None
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            self._signature = None
            if self.snapshot["tasks"]:
                raise
            return {"tasks": []}
        signature = stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
        if signature == self._signature:
            return self.snapshot
        snapshot = load_snapshot(self.path)
        if not snapshot["tasks"] and self.snapshot["tasks"] and not self.path.exists():
            raise FileNotFoundError
        self._signature = signature
        return snapshot

    def refresh(self, now, seconds):
        """Advance clocks. Signal changes beyond the ticking time label."""
        old_warning = self.warning
        try:
            snapshot = self._read(seconds)
        except (OSError, ValueError, RecursionError):
            snapshot = self.snapshot
            self.warning = ("Cannot read file. Showing last valid data." if snapshot["tasks"]
                            else "Cannot read file. Check the path and JSON.")
        else:
            self.warning = ""
        if self.managed:
            from progress_store import TTL
            expired = {t["id"] for t in snapshot["tasks"]
                       if type(t.get("finishedAt")) in (int, float) and t["finishedAt"] + TTL <= now}
            if expired:
                # The last publisher may already have exited. Hide expired results
                # without writing to the source file or dropping live children.
                snapshot = dict(snapshot, tasks=[dict(t) for t in snapshot["tasks"] if t["id"] not in expired])
                for task in snapshot["tasks"]:
                    if task.get("parent") in expired:
                        task.pop("parent")
                if snapshot.get("featured") in expired:
                    snapshot.pop("featured")
        if snapshot == self.snapshot:
            changed = old_warning != self.warning
            for task in self.tasks:
                changed |= task.advance(now)
            return changed
        self.snapshot = snapshot
        self.received = now
        self.tasks = processes(snapshot, now, self.received)
        # Without a timestamp a dismissal only lasts until the task goes away or resumes.
        self.closed_here = {t.id: t.status for t in self.tasks
                            if t.timestamp is None and self.closed_here.get(t.id) == t.status}
        self._filter_closed()
        return True

    def _filter_closed(self):
        self.tasks = [t for t in self.tasks if not t.closable or
                      (t.id not in self.closed_here and self._key(t) not in self.closed)]
        visible = {t.id for t in self.tasks}
        for task in self.tasks:
            if task.parent not in visible:
                task.parent = None
        if self.pinned not in visible:
            self.pinned = None

    def close_selected(self):
        selected = self.selected
        task = next((t for t in self.tasks if t.id == selected), None)
        if not task or not task.closable:
            return
        if self.preferences and task.timestamp is not None:
            key = self._key(task)
            self.closed.add(key)
            try:
                if self.path.resolve() == self.preferences.resolve():
                    raise OSError("The snapshot is also the preferences file")
                self.preferences.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with locked(self.preferences):
                    save(self.preferences, (self._saved_keys() + [key])[-500:])
            except (OSError, ValueError):
                self.preference_warning = "Closed for this session only. Could not save preferences."
        else:
            self.closed_here[task.id] = task.status
        self._filter_closed()

    def select(self, direction):
        if self.tasks and direction:
            selected = self.selected
            index = next(i for i, t in enumerate(self.tasks) if t.id == selected)
            self.pinned = self.tasks[(index + direction) % len(self.tasks)].id
        else:
            self.pinned = None

    @property
    def source(self):
        return self.path.name if self.path is not None else "Simulation"

    def frame(self, columns, rows):
        return render(self.tasks, self.selected, columns, rows, source=self.source,
                      warning=self.warning or self.preference_warning,
                      closed=bool(self.snapshot["tasks"]) and not self.tasks)


def main():
    shared = bool(os.getenv("PBAR_LAUNCHER"))
    parser = argparse.ArgumentParser(prog="pbar" if shared else None, description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", help="Use a different file than ~/.the-progress-bar/progress.json"
                        if shared else "Override PROGRESS_FILE and .progress.json")
    source.add_argument("--demo", action="store_true", help="Simulate processes in memory")
    parser.add_argument("--once", action="store_true", help="Print one plain-text snapshot and exit")
    parser.add_argument("--no-color", action="store_true", help="Disable colors and large digits")
    args = parser.parse_args()
    monitor = Monitor(None if args.demo else progress_path(args.file),
                      managed=shared and not args.demo and not args.file)
    if sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    if args.once or not (sys.stdout.isatty() and sys.stdin.isatty()) or os.getenv("TERM") == "dumb":
        monitor.refresh(time.time(), 0)
        print(*monitor.frame(shutil.get_terminal_size().columns, 120), sep="\n")
        return 2 if monitor.warning else 0
    if args.no_color:
        os.environ["NO_COLOR"] = "1"
    try:
        from terminal_tui import ProgressApp
    except ModuleNotFoundError as error:
        print(f"Interactive monitor needs {error.name}. Run track.py --setup or install "
              "requirements-tui.txt in your environment. Use --once for plain text.", file=sys.stderr)
        return 2
    ProgressApp(monitor).run()


if __name__ == "__main__":
    sys.exit(main())
