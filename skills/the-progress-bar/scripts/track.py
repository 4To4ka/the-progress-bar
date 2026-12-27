#!/usr/bin/env python3
"""Install The Progress Bar and publish local updates from Python or a command runner."""
import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import importlib.util
import os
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
LOCK = "requirements-tui.txt"
FILES = ("progress.py", "progress_store.py", "progress_sync.py", "index.html",
         "terminal.py", "terminal_view.py", "terminal_tui.py", LOCK)
HOME = Path.home() / ".the-progress-bar"
APP = HOME / "app"
SNAPSHOT = HOME / "progress.json"
STORE = HOME / "progress.db"
VENV = HOME / "venv"
WINDOWS = os.name == "nt"
PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")
BIN = (Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "Programs/The Progress Bar/bin"
       if WINDOWS else Path.home() / ".local/bin")
LAUNCHER = BIN / ("pbar.cmd" if WINDOWS else "pbar")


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


def create_env(temp):
    # Minimal Linux Python installations may omit venv or its bundled pip.
    if importlib.util.find_spec("venv") and importlib.util.find_spec("ensurepip"):
        subprocess.run([sys.executable, "-I", "-m", "venv", str(VENV)], check=True)
        return
    if sys.version_info < (3, 10):
        version = "20.39.1"
        digest = "8a22f3495357316e30db13f4bdee8487fe27137fa94d383ba1e6fe3e242b6165"
    else:
        version = "21.19.0"
        digest = "11c4c3b88e56e174211a9177cf82642c50b3af261cd778033859c2c93cd2d03a"
    url = f"https://github.com/pypa/virtualenv/releases/download/{version}/virtualenv.pyz"
    bootstrap = temp / "virtualenv.pyz"
    with urlopen(url, timeout=60) as response:
        payload = response.read()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("virtualenv checksum mismatch. Download discarded.")
    bootstrap.write_bytes(payload)
    subprocess.run([sys.executable, "-I", str(bootstrap), "--no-download", "--no-periodic-update",
                    "--app-data", str(temp / "cache"), str(VENV)], check=True)


@contextmanager
def prepare_env(requirements, temp):
    """Build in the final location because venv scripts embed absolute paths."""
    marker = VENV / ".pbar-lock"
    digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
    if VENV.is_symlink() or (VENV.exists() and not marker.is_file()):
        raise ValueError(f"Unmanaged environment at {VENV}. Existing files left intact.")
    if PYTHON.is_file() and marker.read_text() == digest:
        yield
        return
    backup = temp / "previous-venv"
    if VENV.exists():
        VENV.rename(backup)
    try:
        create_env(temp)
        subprocess.run([str(PYTHON), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                        "install", "--quiet", "--only-binary=:all:", "--require-hashes",
                        "-r", str(requirements)], check=True)
        subprocess.run([str(PYTHON), "-I", "-c", "from textual.app import App"], check=True)
        marker.write_text(digest)
        yield
    except BaseException:
        if VENV.exists():
            VENV.rename(temp / "failed-venv")
        if backup.exists():
            backup.rename(VENV)
        raise


def launcher_text():
    if WINDOWS:
        return r'''@echo off
@rem Managed by The Progress Bar
setlocal
set "PBAR_LAUNCHER=1"
set "PROGRESS_FILE=%USERPROFILE%\.the-progress-bar\progress.json"
"%USERPROFILE%\.the-progress-bar\venv\Scripts\python.exe" -EsB "%USERPROFILE%\.the-progress-bar\app\terminal.py" %*
'''
    return '''#!/bin/sh
# Managed by The Progress Bar
export PBAR_LAUNCHER=1
export PROGRESS_FILE="$HOME/.the-progress-bar/progress.json"
exec "$HOME/.the-progress-bar/venv/bin/python" -EsB "$HOME/.the-progress-bar/app/terminal.py" "$@"
'''


def install_launcher():
    found = shutil.which("pbar")
    command = launcher_text().encode("utf-8")
    if (LAUNCHER.is_symlink() or (found and Path(found).absolute() != LAUNCHER)
            or (LAUNCHER.exists() and (not LAUNCHER.is_file() or LAUNCHER.read_bytes() != command))):
        print(f"Existing pbar left intact at {found or LAUNCHER}. Use track.py --watch.", file=sys.stderr)
        return
    BIN.mkdir(parents=True, exist_ok=True)
    if not LAUNCHER.exists():
        with LAUNCHER.open("xb") as stream:
            stream.write(command)
    if not WINDOWS:
        LAUNCHER.chmod(0o755)
    print(f"Monitor: {LAUNCHER}")
    if not shutil.which("pbar"):
        if WINDOWS:
            print(f"Add {BIN} to your user Path and reopen the terminal.")
        else:
            print('Add to your shell profile: export PATH="$HOME/.local/bin:$PATH"')


def setup(args=()):
    parser = argparse.ArgumentParser(prog="track.py --setup",
                                     description="Install The Progress Bar or reuse the local installation.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--repo", default=GITHUB_REPO, help="GitHub owner/repository (default: %(default)s)")
    source.add_argument("--from-dir", type=Path, help="Trusted local checkout of The Progress Bar")
    parser.add_argument("--ref", default="main", help="GitHub branch, tag or commit (default: %(default)s)")
    parser.add_argument("--upgrade", action="store_true", help="Refresh the installed program from the chosen source")
    parser.add_argument("--no-tui", action="store_true", help="Skip Textual and pbar installation")
    options = parser.parse_args(args)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        temp = Path(tmp)
        stage = APP
        if not APP.exists() or options.upgrade:
            stage = temp / "app"
            stage.mkdir()
            if options.from_dir:
                for name in FILES:
                    shutil.copyfile(options.from_dir / name, stage / name)
            else:
                download(options.repo, options.ref, stage)
        if not all((stage / name).is_file() for name in FILES):
            raise ValueError(f"Older or incomplete installation at {APP}. Run track.py --setup --upgrade.")
        if APP.is_symlink() or (options.upgrade and APP.exists() and
                                any(p.name not in (*FILES, "__pycache__") for p in APP.iterdir())):
            raise ValueError(f"Unexpected files at {APP}. Existing files left intact.")
        # Keep the old app and environment until installation succeeds.
        backup = temp / "previous-app"
        with nullcontext() if options.no_tui else prepare_env(stage / LOCK, temp):
            if stage != APP and APP.exists():
                APP.rename(backup)
            try:
                if stage != APP:
                    stage.rename(APP)
                if not options.no_tui:
                    install_launcher()
            except BaseException:
                if stage != APP and APP.exists():
                    APP.rename(stage)
                if backup.exists():
                    backup.rename(APP)
                raise
    print(f"Viewer: {APP / 'index.html'}")
    print(f"Store: {STORE}")
    managed = HOME / "progress.managed.json"
    print(f"Snapshot: {managed if managed.exists() or SNAPSHOT.exists() and not STORE.exists() else SNAPSHOT}")


def report(task_id, **fields):
    """Call the installed reporter in-process. Use background=False to queue delivery only."""
    program = APP / "progress.py"
    if not program.is_file():
        raise ValueError("Run setup() first.")
    if "file" not in fields and "store" not in fields:
        fields["store"] = STORE
    sys.path.insert(0, str(APP))
    try:
        publish = run_path(str(program))["report"]
        return publish(task_id, **fields)
    finally:
        sys.path.remove(str(APP))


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
    if watch:
        python = str(PYTHON) if PYTHON.is_file() else sys.executable
        return subprocess.call([python, "-EsB", str(program), *args[1:]],
                               env=dict(os.environ, PROGRESS_FILE=str(SNAPSHOT), PBAR_LAUNCHER="1"))
    # Everything after --run belongs to the child, including any --file it takes.
    split = args.index("--run") if "--run" in args else len(args)
    explicit = any(arg.split("=", 1)[0] in ("--file", "--store") for arg in args[:split])
    target = [] if explicit else ["--store", str(STORE)]
    return subprocess.call([sys.executable, "-EsB", str(program), *target, *args])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
