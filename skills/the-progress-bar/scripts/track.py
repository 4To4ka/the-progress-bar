#!/usr/bin/env python3
"""Install The Progress Bar and publish local updates from Python or a command runner."""
import argparse
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote
from urllib.request import urlopen
import zipfile


GITHUB_REPO = "4To4ka/the-progress-bar"
FILES = ("progress.py", "index.html", "terminal.py", "terminal_view.py")
HOME = Path.home() / ".the-progress-bar"
APP = HOME / "app"
SNAPSHOT = HOME / "progress.json"


def download(repo, ref, destination):
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", repo):
        raise ValueError("Supply the trusted GitHub owner/repository with --repo or use --from-dir.")
    url = f"https://codeload.github.com/{repo}/zip/{quote(ref, safe='')}"
    with tempfile.TemporaryFile(dir=HOME) as data:
        with urlopen(url, timeout=30) as response:
            shutil.copyfileobj(response, data)
        with zipfile.ZipFile(data) as archive:
            for name in FILES:
                # GitHub wraps the repository in one directory. Ignore all other entries.
                matches = [p for p in archive.namelist() if p.count("/") == 1 and p.endswith("/" + name)]
                if len(matches) != 1:
                    raise ValueError(f"Expected one top-level {name} in the archive.")
                (destination / name).write_bytes(archive.read(matches[0]))


def setup(args=()):
    parser = argparse.ArgumentParser(prog="track.py --setup",
                                     description="Install The Progress Bar or reuse the local installation.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--repo", default=GITHUB_REPO, help="GitHub owner/repository (default: %(default)s)")
    source.add_argument("--from-dir", type=Path, help="Trusted local checkout of The Progress Bar")
    parser.add_argument("--ref", default="main", help="GitHub branch, tag or commit (default: %(default)s)")
    options = parser.parse_args(args)
    if not APP.exists():
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=HOME) as tmp:
            stage = Path(tmp) / "app"
            stage.mkdir()
            if options.from_dir:
                for name in FILES:
                    shutil.copyfile(options.from_dir / name, stage / name)
            else:
                download(options.repo, options.ref, stage)
            stage.rename(APP)
    if not all((APP / name).is_file() for name in FILES):
        raise ValueError(f"Incomplete installation at {APP}. Existing files left intact.")
    print(f"Viewer: {APP / 'index.html'}")
    print(f"Snapshot: {SNAPSHOT}")


def report(task_id, **fields):
    """Use the installed reporter directly in a Python host without spawning a process."""
    program = APP / "progress.py"
    if not program.is_file():
        raise ValueError("Run setup() first.")
    publish = run_path(str(program))["report"]
    return publish(task_id, file=SNAPSHOT, **fields)


def main(args):
    if args[:1] == ["--setup"]:
        setup(args[1:])
        return 0
    watch = args[:1] == ["--watch"]
    program = APP / ("terminal.py" if watch else "progress.py")
    if not program.is_file():
        raise ValueError("Run track.py --setup first.")
    # Keep both the snapshot and its lock outside the caller's working tree,
    # even if the shell already defines PROGRESS_FILE.
    flags = args[1:] if watch else args
    # Everything after --run belongs to the child, including any --file it takes.
    split = flags.index("--run") if "--run" in flags else len(flags)
    return subprocess.call([sys.executable, "-EsB", str(program), *flags[:split],
                            "--file", str(SNAPSHOT), *flags[split:]])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(str(error))
