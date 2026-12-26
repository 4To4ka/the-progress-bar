#!/usr/bin/env python3
"""Example producer: count regular files in one directory via an existing SSH login."""
import argparse
import math
import shlex
import subprocess
import time

from progress import report

# The remote machine receives only the directory argument. Return a single count,
# never filenames. An unreadable or missing directory must not be reported as zero.
COUNTER = """import os, sys
with os.scandir(os.path.expanduser(sys.argv[1])) as entries:
    print(sum(entry.is_file(follow_symlinks=False) for entry in entries))
"""


def count_files(host, directory, timeout):
    command = shlex.join(["python3", "-c", COUNTER, directory])
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", "--", host, command],
                            capture_output=True, check=True, timeout=timeout)
    count = result.stdout.strip()
    if not count.isdigit():
        raise ValueError("Expected one file count")
    return int(count)


def watch(host, directory, *, id="remote", title="Remote files", file=None,
          interval=10, timeout=8, total=None):
    if not all(math.isfinite(n) and n > 0 for n in (interval, timeout)) or (total is not None and total <= 0):
        raise ValueError("Interval, timeout and optional target must be positive")
    view = {"main": "files", "visual": "files", "icon": "index", "accent": "mint"}
    if total is not None:
        view.update(secondary="{percent}%", context=f"Target {total} files")
    report(id, file=file, title=title, replace=True, view=view, staleAfter=2 * interval + timeout,
           metrics={"files": {"label": "Files"}})
    while True:
        try:
            count = count_files(host, directory, timeout)
        except (subprocess.SubprocessError, ValueError):
            report(id, file=file, status="stale")
        else:
            done = total is not None and count >= total
            # A directory can grow past the target between polls. Keep the actual count.
            progress = {} if total is None else {"percent": min(100, count * 100 / total)}
            report(id, file=file, metrics={"files": count}, status="complete" if done else "running", **progress)
            if done:
                return
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="SSH host or configured alias")
    parser.add_argument("directory", help="Remote directory (not recursive)")
    parser.add_argument("--id", default="remote")
    parser.add_argument("--title", default="Remote files")
    parser.add_argument("--file")
    parser.add_argument("--total", type=int, help="Stop once at least this many files exist")
    parser.add_argument("--interval", type=float, default=10)
    parser.add_argument("--timeout", type=float, default=8)
    try:
        watch(**vars(parser.parse_args()))
    except KeyboardInterrupt:
        return
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
