#!/usr/bin/env python3
"""Watch the same local progress file as the gallery, directly in a terminal."""
import argparse
from contextlib import contextmanager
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
    def __init__(self, path):
        self.path = path
        self.snapshot = {"tasks": []}
        self.received = 0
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

    def refresh(self, now, seconds):
        if self.path is None:
            snapshot = demo(seconds)
        else:
            try:
                snapshot = load_snapshot(self.path)
                if not snapshot["tasks"] and self.snapshot["tasks"] and not self.path.exists():
                    raise FileNotFoundError
            except (OSError, ValueError, RecursionError):
                snapshot = self.snapshot
                self.warning = ("Cannot read file. Showing last valid data." if snapshot["tasks"]
                                else "Cannot read file. Check the path and JSON.")
            else:
                self.warning = ""
        # A manually supplied file might omit updatedAt. Re-reading unchanged
        # data must not continuously restart its staleAfter timeout.
        if snapshot != self.snapshot:
            self.snapshot = snapshot
            self.received = now
        self.tasks = processes(snapshot, now, self.received)
        # Without a timestamp a dismissal only lasts until the task goes away or resumes.
        self.closed_here = {t.id: t.status for t in self.tasks
                            if t.timestamp is None and self.closed_here.get(t.id) == t.status}
        self._filter_closed()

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
            index = next(i for i, t in enumerate(self.tasks) if t.id == self.selected)
            self.pinned = self.tasks[(index + direction) % len(self.tasks)].id
        else:
            self.pinned = None

    def frame(self, columns, rows, tick=None, mono=False):
        return render(self.tasks, self.selected, columns, rows, tick=tick, mono=mono,
                      source=self.path.name if self.path is not None else "Simulation",
                      warning=self.warning or self.preference_warning, manual=self.pinned is not None,
                      closed=bool(self.snapshot["tasks"]) and not self.tasks)


@contextmanager
def keyboard():
    if os.name == "nt":
        import ctypes
        import msvcrt

        def read():
            if not msvcrt.kbhit():
                time.sleep(.025)
                return ""
            key = msvcrt.getwch()
            if key in ("\x00", "\xe0"):
                return {"H": "k", "P": "j"}.get(msvcrt.getwch(), "")
            return key

        console = ctypes.windll.kernel32
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))
        mode = ctypes.c_ulong()
        if not console.GetConsoleMode(handle, ctypes.byref(mode)) or not console.SetConsoleMode(handle, mode.value | 4):
            raise ctypes.WinError()
        try:
            yield read
        finally:
            console.SetConsoleMode(handle, mode)
    else:
        import select
        import termios
        import tty

        fd = sys.stdin.fileno()

        def read():
            if not select.select([fd], [], [], .1)[0]:
                return ""
            key = os.read(fd, 1)
            if key == b"\x1b":
                while len(key) < 3 and select.select([fd], [], [], .025)[0]:
                    part = os.read(fd, 1)
                    if not part:
                        break
                    key += part
                return {b"\x1b[A": "k", b"\x1b[B": "j", b"\x1bOA": "k", b"\x1bOB": "j"}.get(key, "")
            return key.decode("ascii", "ignore") if key else "q"

        saved = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            yield read
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def watch(monitor, mono):
    start = time.monotonic()
    refresh_at = 0
    previous, size = [], None
    with keyboard() as read:
        try:
            print("\033[?1049h\033[?25l", end="", flush=True)
            while True:
                elapsed = time.monotonic() - start
                if elapsed >= refresh_at:
                    monitor.refresh(time.time(), elapsed)
                    refresh_at = elapsed + .5
                columns, rows = shutil.get_terminal_size()
                lines = monitor.frame(columns - 1, rows, int(elapsed * 8), mono)
                output = []
                if size != (columns, rows) or len(previous) != len(lines):
                    size = columns, rows
                    previous = []
                    output.append("\033[2J")
                x = max(1, (columns - 100) // 2 + 1)
                y = min(3, (rows - len(lines)) // 2) + 1
                for i, line in enumerate(lines):
                    if not previous or previous[i] != line:
                        output.append(f"\033[{y + i};{x}H{line}\033[K")
                if output:
                    print("".join(output), end="", flush=True)
                previous = lines
                key = read().lower()
                if key in ("q", "\x03"):
                    break
                if key in ("j", "k", "a"):
                    monitor.select({"j": 1, "k": -1, "a": 0}[key])
                elif key == "x":
                    monitor.close_selected()
        finally:
            print("\033[0m\033[?25h\033[?1049l", end="", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", help="Override PROGRESS_FILE and .progress.json")
    source.add_argument("--demo", action="store_true", help="Simulate processes in memory")
    parser.add_argument("--once", action="store_true", help="Print one plain-text snapshot and exit")
    parser.add_argument("--no-color", action="store_true", help="Disable colors and large digits")
    args = parser.parse_args()
    monitor = Monitor(None if args.demo else progress_path(args.file))
    if sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    if args.once or not (sys.stdout.isatty() and sys.stdin.isatty()) or os.getenv("TERM") == "dumb":
        monitor.refresh(time.time(), 0)
        print(*monitor.frame(shutil.get_terminal_size().columns, 120), sep="\n")
        return 2 if monitor.warning else 0
    try:
        watch(monitor, args.no_color or bool(os.getenv("NO_COLOR")))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
