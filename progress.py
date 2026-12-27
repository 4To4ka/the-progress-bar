#!/usr/bin/env python3
"""Publish local progress snapshots from an agent or script. No server required."""
import argparse
import contextlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

# Keep in sync with the standalone gallery. Only the name and explicit view
# overrides are persisted, so defaults can respond to newly available data.
PRESETS = {
    "progress": dict(icon="build", accent="blue", visual="none"),
    "count": dict(icon="index", accent="gray", main="current", visual="none"),
    "steps": dict(icon="agent", accent="mint", visual="steps"),
    "metric": dict(icon="active", accent="orange", series="auto"),
    "speed": dict(icon="download", accent="blue", series="speed", label="Speed", unit="MB/s"),
    "loss": dict(icon="train", accent="violet", series="loss", label="Loss"),
}
VIEWS = ("auto", *PRESETS)
STATES = ("running", "waiting", "paused", "stale", "failed", "complete")
ID = re.compile(r"[A-Za-z0-9_-]{1,48}")
MAX_BYTES = 512 * 1024
DEFAULT_FILE = ".progress.json"
TEXT_LIMITS = {"title": 120, "shortTitle": 32, "unit": 24, "label": 40, "note": 200, "metricUnit": 24}
NUMBERS = {"current", "total", "percent", "eta", "value", "elapsed", "staleAfter"}
FIELDS = set(TEXT_LIMITS) | NUMBERS | {"steps", "step", "status", "display", "preset", "parent", "metrics", "view"}
PLACEHOLDERS = {"current", "total", "percent", "unit", "stage", "step", "steps", "note", "title", "value"}
RESERVED = PLACEHOLDERS | {"auto", "none", "constructor", "prototype"}
VIEW_OPTIONS = {
    "icon": ("download", "train", "build", "agent", "index", "active", "unit", "camera", "clock", "list", "check"),
    "accent": ("blue", "violet", "orange", "mint", "gray"),
    "time": ("auto", "eta", "elapsed", "none"),
}
VIEW_FIELDS = ("main", "visual", "secondary", "context", *VIEW_OPTIONS)


def hide_on_windows(path):
    if os.name == "nt":
        import ctypes
        import stat
        attrs = path.stat().st_file_attributes
        if not attrs & stat.FILE_ATTRIBUTE_HIDDEN:
            if not ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | stat.FILE_ATTRIBUTE_HIDDEN):
                raise ctypes.WinError()


@contextlib.contextmanager
def locked(path):
    # A separate lock survives replacing the data file and serializes parallel jobs.
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        if path.name.startswith("."):
            hide_on_windows(lock_path)
        yield


def number(n):
    return type(n) in (float, int) and abs(n) <= 1e15 and math.isfinite(n)


def text(value, limit, field):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field} must have 1–{limit} characters")


def check_fields(obj, allowed, name):
    if not isinstance(obj, dict) or not obj.keys() <= allowed:
        raise ValueError(f"Expected a {name} object with supported fields: {', '.join(sorted(allowed))}")


def metric_patch(data):
    return {"value": data} if number(data) else data


def update_metrics(previous, changes):
    if not isinstance(changes, dict):
        raise ValueError("metrics must be an object")
    metrics = dict(previous)
    for key, raw in changes.items():
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,39}", key) or key in RESERVED:
            raise ValueError("Use a non-reserved metric name starting with a letter (up to 40 characters)")
        patch = metric_patch(raw)
        check_fields(patch, {"label", "value", "unit", "precision", "history"}, "metric")
        old = metric_patch(metrics.get(key, {}))
        metric = {**old, **patch}
        if old.get("unit") != metric.get("unit"):
            # Never reuse a measurement in different units.
            metric = {k: v for k, v in metric.items() if k not in ("value", "history")} | patch
        for field, limit in (("unit", 24), ("label", 40)):
            if field in metric:
                text(metric[field], limit, field)
        if "precision" in metric and (type(metric["precision"]) is not int or not 0 <= metric["precision"] <= 6):
            raise ValueError("precision must be an integer from 0 to 6")
        history = metric.get("history", [])
        if not isinstance(history, list) or len(history) > 90 or not all(map(number, history)):
            raise ValueError("Metric history accepts up to 90 finite numbers")
        if "value" in metric and not number(metric["value"]):
            raise ValueError("A metric value must be a finite number")
        if "history" in patch and "value" not in patch:
            metric.pop("value", None)
            if history:
                metric["value"] = history[-1]
        if "value" in patch and ("history" not in patch or not history or history[-1] != patch["value"]):
            metric["history"] = (history + [patch["value"]])[-90:]
        metrics[key] = metric
    return metrics


def select_preset(task):
    """Keep automatic detection and the original display shortcuts compatible."""
    if "preset" in task and "display" in task:
        raise ValueError("Choose either preset or display")
    mode = task.get("preset", task.get("display", "auto"))
    if mode not in VIEWS:
        raise ValueError("Unknown preset or display")
    if mode == "auto":
        if "value" in task or task.get("history"):
            speed = re.search(r"/(s|sec|min|h)$", task.get("metricUnit", ""), re.I)
            mode = "loss" if task.get("label", "").lower() == "loss" else "speed" if speed else "metric"
        else:
            count = "current" in task and "total" not in task
            mode = "steps" if task.get("steps") else "count" if count else "progress"
    if mode == "steps" and not task.get("steps"):
        raise ValueError("steps needs --steps")
    if mode == "count" and "current" not in task:
        raise ValueError("count needs --current")

    return mode


def resolve_view(task):
    """Resolve presentation without writing defaults into the task or its series."""
    mode = select_preset(task)
    preset = PRESETS[mode]
    explicit = task.get("preset", "auto") != "auto"
    metrics = {k: metric_patch(v) for k, v in task.get("metrics", {}).items()}
    if "value" in task or task.get("history"):
        metrics["value"] = {k: task[k] for k in ("value", "history", "label") if k in task}
        if "metricUnit" in task:
            metrics["value"]["unit"] = task["metricUnit"]
    first = next(iter(metrics), None)
    series = None
    if "series" in preset:
        key = preset["series"]
        preferred = first if key == "auto" else key
        series = preferred if explicit and preferred in metrics else "value"
        if series not in metrics:
            if not explicit:
                raise ValueError(f"{mode} needs --value")
            hint = "a named metric" if key == "auto" else f"--set {key}=NUMBER"
            raise ValueError(f"{mode} needs {hint} or --value")
        metric = metrics[series]
        if key == "speed" and (metric.get("value", 0) < 0 or any(v < 0 for v in metric.get("history", []))):
            raise ValueError("speed cannot be negative")
        # A speed reading already carries a unit. Omit the redundant default
        # label in a secondary line, but keep it in the main caption.
        label = "Value" if series == "value" else series
        metrics[series] = dict(label=preset.get("label", label), unit=preset.get("unit", ""),
                               compact=key == "speed" and "label" not in metric) | metric
    if "value" in metrics and "label" not in metrics["value"]:
        metrics["value"]["label"] = "Value"

    view = dict(icon=preset["icon"], accent=preset["accent"])
    known = "percent" in task or "total" in task or task.get("status") == "complete"
    # Legacy terminal displays select the chart independently, even when
    # count or steps selects the headline. Only a preset sets both defaults.
    simple = "view" not in task and "metrics" not in task
    staged = (explicit or simple) and mode == "steps"
    if explicit:
        view.update(main="percent" if known else series, visual=series or preset["visual"])
    if staged:
        view["main"] = "percent" if known else "step"
    elif (explicit or simple) and "main" in preset:
        view["main"] = preset["main"]
    view.update(task.get("view", {}))
    if view.get("main", "auto") == "auto":
        fallback = "current" if "current" in task else "stage" if task.get("steps") else None
        view["main"] = "percent" if known else first or fallback
    if view.get("visual", "auto") == "auto":
        view["visual"] = first or ("steps" if task.get("steps") else "none")
    if staged:
        view.setdefault("secondary", "{stage}" if view["main"] != "stage" else "")
        if view["main"] != "step":
            view.setdefault("context", "Stage {step} of {steps}")
    elif explicit and not series and view["visual"] not in metrics:
        view.setdefault("secondary", "")
    main, visual = view["main"], view["visual"]
    if explicit and series and series != main:
        other = series
    elif visual in metrics and visual != main:
        other = visual
    else:
        other = next((k for k in metrics if k != main), None)
    return view, metrics, other


def validate_view(task):
    view = task.get("view", {})
    check_fields(view, set(VIEW_FIELDS), "view")
    sources = set(task.get("metrics", {}))
    if "value" in task or task.get("history"):
        sources.add("value")
    choices = dict(VIEW_OPTIONS, main=sources | {"auto", "percent", "current", "stage"},
                   visual=sources | {"auto", "none", "steps"})
    for key, allowed in choices.items():
        if key in view and (not isinstance(view[key], str) or view[key] not in allowed):
            raise ValueError(f"Invalid view.{key}. Choose from {', '.join(sorted(allowed))}")
    for key in ("secondary", "context"):
        if key not in view:
            continue
        template = view[key]
        text(template, 160, key)
        names = re.findall(r"\{([^{}]*)\}", template)
        rest = re.sub(r"\{[^{}]*\}", "", template)
        if "{" in rest or "}" in rest or not set(names) <= PLACEHOLDERS | sources:
            raise ValueError(f"Invalid placeholder in view.{key}")


def validate(task):
    if any(not isinstance(task[k], str) or not ID.fullmatch(task[k]) for k in ("id", "parent") if k in task):
        raise ValueError("Use 1–48 letters, digits, hyphens or underscores for IDs.")
    if "title" not in task:
        raise ValueError("New tasks need --title")
    if task.get("status", "running") not in STATES:
        raise ValueError("Unknown status")
    for key, limit in TEXT_LIMITS.items():
        if key in task:
            text(task[key], limit, key)
    for key in (NUMBERS | {"updatedAt", "startedAt", "etaSetAt", "watchStartedAt"}) & task.keys():
        n = task[key]
        if not number(n) or (n < 0 and key != "value") or (key == "staleAfter" and n == 0):
            raise ValueError(f"Invalid {key}")
    if task.get("percent", 0) > 100:
        raise ValueError("percent must be 0–100")
    if "total" in task and ("current" not in task or task["total"] <= 0 or task["current"] > task["total"]):
        raise ValueError("Expected 0 <= current <= total and total > 0")
    steps = task.get("steps", [])
    if not isinstance(steps, list) or len(steps) > 32:
        raise ValueError("Use up to 32 step names")
    for title in steps:
        text(title, 60, "step name")
    if "step" in task and (type(task["step"]) is not int or not 1 <= task["step"] <= len(steps)):
        raise ValueError("step is a one-based index into steps")
    history = task.get("history", [])
    if not isinstance(history, list) or len(history) > 256 or not all(map(number, history)):
        raise ValueError("History accepts up to 256 finite numbers")
    validate_view(task)
    resolve_view(task)


def merge_task(task, patch):
    task = dict(task)
    patch = dict(patch)
    if "preset" in patch:
        if "display" in task or patch["preset"] != task.get("preset", "auto"):
            task.pop("view", None)
        task.pop("display", None)
    elif "display" in patch and "preset" in task:
        task.pop("preset")
        task.pop("view", None)
    if "metrics" in patch:
        task["metrics"] = update_metrics(task.get("metrics", {}), patch.pop("metrics"))
    if "view" in patch:
        view = patch.pop("view")
        if not isinstance(view, dict):
            raise ValueError("view must be an object")
        task["view"] = {**task.get("view", {}), **view}
    if "current" in patch and "percent" not in patch:
        task.pop("percent", None)
    if "steps" in patch and "step" not in patch:
        task["step"] = 1
    if "metricUnit" in patch and task.get("metricUnit") != patch["metricUnit"]:
        task.pop("history", None)
        task.pop("value", None)
    if "value" in patch:
        task["history"] = (task.get("history", []) + [patch["value"]])[-90:]
    task.update(patch)
    validate(task)
    return task


def save(path, snapshot):
    payload = (json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
    if len(payload) > MAX_BYTES:
        raise ValueError("Snapshot exceeds 512 KiB")
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            out.write(payload)
        if path.name.startswith("."):
            hide_on_windows(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def progress_path(file=None):
    return Path(file or os.environ.get("PROGRESS_FILE") or DEFAULT_FILE)


def load_snapshot(path):
    if not path.exists():
        return {"version": 1, "tasks": []}
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("File too large")
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(snapshot, dict) or type(snapshot.get("version")) is not int or snapshot["version"] != 1
            or not isinstance(snapshot.get("tasks"), list) or len(snapshot["tasks"]) > 100):
        raise ValueError("Expected a version 1 progress file with up to 100 tasks")
    ids = set()
    roots = set()
    for task in snapshot["tasks"]:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not ID.fullmatch(task["id"]):
            raise ValueError("Expected a task with a valid ID")
        if task["id"] in ids:
            raise ValueError("Duplicate process ID")
        if "metrics" in task:
            update_metrics({}, task["metrics"])
        validate(task)
        ids.add(task["id"])
        if "parent" not in task:
            roots.add(task["id"])
    if any(t["parent"] not in roots for t in snapshot["tasks"] if "parent" in t):
        raise ValueError("A subtask needs a top-level parent")
    if "featured" in snapshot and (not isinstance(snapshot["featured"], str) or snapshot["featured"] not in ids):
        raise ValueError("Featured process not found")
    return snapshot


def apply_update(id, previous, fields, *, now, replace=False, clear_eta=False,
                 start_watch=False, owner=None):
    """Apply one measurement under the caller's file lock or database transaction."""
    check_fields(fields, FIELDS, "task")
    # A detached observer must never overwrite a later result or recreate a removed task.
    if owner is not None and (not previous or previous.get("watchStartedAt") != owner):
        return None
    if start_watch and previous and "watchStartedAt" in previous:
        raise ValueError("This job already has an observer. Update its ETA without starting it again.")
    task = previous or {"id": id}
    if replace:
        keep = {"id", "title", "shortTitle", "parent", "startedAt"}
        if "watchStartedAt" in task:
            keep.update(("watchStartedAt", "staleAfter", "status"))
        task = {k: v for k, v in task.items() if k in keep}
    task = merge_task(task, fields)
    if start_watch:
        task["watchStartedAt"] = now
        task.setdefault("staleAfter", 45)
    finished = task.get("status") in ("complete", "failed", "stale")
    if finished or (owner is not None and "status" in fields):
        task.pop("watchStartedAt", None)
    if owner is not None and fields.get("status") == "complete":
        task.pop("note", None)
    if clear_eta or finished:
        task.pop("eta", None)
        task.pop("etaSetAt", None)
    elif "eta" in fields:
        # A heartbeat or unrelated metric must not restart the countdown.
        task["etaSetAt"] = now
    task.setdefault("startedAt", now)
    task["updatedAt"] = now
    return task


def report(id, *, file=None, store=None, session=None, receiver=None, background=True,
           replace=False, focus=False, clear_eta=False, **fields):
    """Publish to a v1 file or an explicit local store. Fields use the JSON names."""
    return _publish(id, fields, file=file, store=store, session=session, receiver=receiver,
                    background=background, replace=replace, focus=focus, clear_eta=clear_eta)


def _publish(id, fields, *, file=None, store=None, session=None, receiver=None, background=True,
             replace=False, focus=False, clear_eta=False, start_watch=False, owner=None):
    options = dict(replace=replace, clear_eta=clear_eta, start_watch=start_watch, owner=owner)
    if store is not None:
        if file is not None:
            raise ValueError("Choose either store or file")
        from progress_store import publish
        return publish(store, id, fields, session=session, receiver=receiver, background=background,
                       focus=focus, **options)
    if session is not None or receiver is not None:
        raise ValueError("Session and receiver require --store")
    path = progress_path(file)
    with locked(path):
        snapshot = load_snapshot(path)
        tasks = snapshot["tasks"]
        previous = next((t for t in tasks if t["id"] == id), None)
        task = apply_update(id, previous, fields, now=time.time(), **options)
        if task is None:
            return None
        if len(tasks) >= 100 and not previous:
            raise ValueError("A snapshot can hold at most 100 tasks")
        if task.get("parent") and (not any(t["id"] == task["parent"] and not t.get("parent") for t in tasks)
               or task["parent"] == id or any(t.get("parent") == id for t in tasks)):
            raise ValueError("The parent must be an existing top-level process. Nesting is one level deep.")
        if focus:
            snapshot["featured"] = id
        if previous is None:
            tasks.append(task)
        else:
            tasks[tasks.index(previous)] = task
        save(path, snapshot)
    return task


@contextlib.contextmanager
def pid_observer(pid):
    """Wait for one process identity, even if its numeric PID is later reused."""
    if pid <= 0 or pid > 2**31 - 1 or pid == os.getpid():
        raise ValueError("Expected the positive PID of another process.")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())

        def exited(seconds):
            result = kernel.WaitForSingleObject(handle, math.ceil(seconds * 1000))
            if result not in (0, 258):  # WAIT_OBJECT_0, WAIT_TIMEOUT
                raise ctypes.WinError(ctypes.get_last_error())
            return result == 0

        try:
            yield exited
        finally:
            kernel.CloseHandle(handle)
        return

    import select
    if hasattr(os, "pidfd_open"):
        fd = os.pidfd_open(pid)
        try:
            poller = select.poll()
            poller.register(fd, select.POLLIN)

            def exited(seconds):
                events = poller.poll(math.ceil(seconds * 1000))
                if events and not (events[0][1] & (select.POLLIN | select.POLLHUP)):
                    raise OSError("Lost process handle.")
                return bool(events)

            yield exited
        finally:
            os.close(fd)
    elif hasattr(select, "kqueue"):
        with contextlib.closing(select.kqueue()) as queue:
            event = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                                  fflags=select.KQ_NOTE_EXIT)
            queue.control([event], 0, 0)
            yield lambda seconds: bool(queue.control(None, 1, seconds))
    else:
        raise OSError("PID observation is unavailable here. Use the job's own completion signal.")


def _observe(id, task, target, exited, child=None):
    """Bind the final result to the original run. Never terminate the job."""
    owner = task["watchStartedAt"]

    def update(**fields):
        try:
            return _publish(id, fields, **target, owner=owner, clear_eta="status" in fields)
        except (OSError, ValueError, RecursionError):
            print("Could not publish the process update.", file=sys.stderr)
            return task  # A transient snapshot error must not interrupt the job.

    try:
        # Wake on exit or a sparse heartbeat. Neither one depends on the ETA.
        while not exited(max(.1, min(15, task["staleAfter"] / 3))):
            task = update()
            if task is None:
                break  # Detached. The command still owns its exit code.
        if child is None:
            if task is not None:
                # Another parent's exit status isn't portable.
                update(status="waiting", note="Process exited. Verify the result.")
            return 0
        code = child.wait()
        if task is not None:
            if code == 0:
                update(status="complete")
            else:
                reason = f"Exit code {code}" if code > 0 else f"Stopped by signal {-code}"
                update(status="failed", note=reason)
        return code if code >= 0 else 128 - code
    except (OSError, KeyboardInterrupt):
        update(status="stale", note="Lost contact with the process")
        raise


def _monitor(id, fields, options, command, pid):
    if fields.get("status", "running") != "running":
        raise ValueError("A process observer must start in the running state.")
    fields["status"] = "running"
    target = {key: options[key] for key in ("file", "store", "session", "background")}
    if pid is not None:
        with pid_observer(pid) as exited:
            task = _publish(id, fields, start_watch=True, **options)
            return _observe(id, task, target, exited=exited)
    if not command:
        raise ValueError("--run needs an executable and its arguments.")
    task = _publish(id, fields, start_watch=True, **options)
    try:
        # Only explicit CLI arguments reach Popen. Never interpret a snapshot as a command.
        child = subprocess.Popen(command)
    except (OSError, ValueError):
        _publish(id, {"status": "failed", "note": "Could not start command"},
                 **target, owner=task["watchStartedAt"], clear_eta=True)
        print("Could not start command.", file=sys.stderr)
        return 127
    # A blocking wait avoids the polling loop of Popen.wait(timeout=...) on POSIX.
    from threading import Event, Thread
    done = Event()

    def wait_for_exit():
        try:
            child.wait()
        finally:
            done.set()

    Thread(target=wait_for_exit, daemon=True).start()
    return _observe(id, task, target, done.wait, child)


def parse_patch(data):
    if len(data) > MAX_BYTES:
        raise ValueError("Update exceeds 512 KiB")
    patch = json.loads(data)
    # Never accept file paths, IDs or reporter controls from a stream.
    check_fields(patch, FIELDS, "task")
    return patch


def cli_patch(args):
    patch = {}
    if args.json is not None:
        if args.json.startswith("@"):
            with Path(args.json[1:]).open("rb") as source:
                patch = parse_patch(source.read(MAX_BYTES + 1))
        else:
            patch = parse_patch(args.json.encode())
    patch.update({k: v for k, v in vars(args).items() if k in FIELDS and v is not None})
    overrides = {k: getattr(args, k) for k in VIEW_FIELDS if getattr(args, k) is not None}
    if overrides:
        view = patch.setdefault("view", {})
        if not isinstance(view, dict):
            raise ValueError("view must be an object")
        view.update(overrides)
    for item in args.set or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError("--set expects NAME=NUMBER")
        metrics = patch.setdefault("metrics", {})
        if not isinstance(metrics, dict) or not isinstance(metric_patch(metrics.get(key, {})), dict):
            raise ValueError("Invalid metric definition")
        metrics[key] = {**metric_patch(metrics.get(key, {})), "value": float(value)}
    return patch


def stream_lines(source):
    """Keep a single noisy producer from buffering unbounded lines in memory."""
    while True:
        line = source.readline(MAX_BYTES + 2)
        if not line:
            return
        if line.endswith(b"\n"):
            line = line[:-1].removesuffix(b"\r")
        elif len(line) > MAX_BYTES:
            tail = line
            while tail and not tail.endswith(b"\n"):
                tail = source.readline(MAX_BYTES)
        yield line


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("id", nargs="?", help="Stable task identifier")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--file", type=Path, help="Override PROGRESS_FILE and .progress.json")
    target.add_argument("--store", type=Path, help="Use a managed SQLite database with a v1 JSON export")
    parser.add_argument("--session", help="Agent session, scopes short task IDs in the store")
    parser.add_argument("--receiver", help="Receiver profile or local, selected once per run")
    parser.add_argument("--no-background", action="store_true", help="Queue updates for a later --sync")
    manage = parser.add_argument_group("store management")
    operation = manage.add_mutually_exclusive_group()
    operation.add_argument("--login", metavar="NAME", help="Pair a new writer profile using --url")
    operation.add_argument("--default", metavar="NAME", help="Set the default writer profile or local")
    operation.add_argument("--sync", action="store_true", help="Send current snapshots, even if empty")
    operation.add_argument("--status-sync", action="store_true", help="List receiver delivery states")
    operation.add_argument("--worker", help=argparse.SUPPRESS)
    manage.add_argument("--device-name", help="Device label for --login")
    manage.add_argument("--url", help="Server base URL for --login")
    manage.add_argument("--project", type=Path, help="Directory for a project-specific --default")
    manage.add_argument("--wait", type=float, default=0, help="Retry --sync for up to this many seconds")
    parser.add_argument("--json", help="Task fields as JSON or @path.json")
    parser.add_argument("--set", nargs="+", action="extend", metavar="NAME=NUMBER", help="Update named measurements")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--stream", action="store_true", help="Read one UTF-8 JSON update per line from stdin")
    source.add_argument("--run", nargs=argparse.REMAINDER, metavar="COMMAND",
                        help="Run a foreground command and report its exit status. Must come last.")
    source.add_argument("--watch-pid", type=int, metavar="PID", help="Observe an existing process until it exits")
    parser.add_argument("--stale-after", dest="staleAfter", type=float, help="Mark running data stale after N seconds")
    style = parser.add_mutually_exclusive_group()
    style.add_argument("--preset", choices=VIEWS, help="Widget defaults, customizable with the view flags")
    style.add_argument("--display", choices=VIEWS, help="Legacy display shortcut")
    view = parser.add_argument_group("widget overrides")
    view.add_argument("--main", help="Headline metric, percent, current, stage or auto")
    view.add_argument("--visual", help="Chart metric, steps, none or auto")
    view.add_argument("--secondary", help="Secondary text, e.g. 'Loss {loss}'")
    view.add_argument("--context", help="Context text, e.g. 'Checked {current} of {total}'")
    for key, choices in VIEW_OPTIONS.items():
        view.add_argument("--" + key, choices=choices)
    parser.add_argument("--status", choices=STATES)
    for name in ("title", "unit", "label", "note", "parent"):
        parser.add_argument("--" + name)
    parser.add_argument("--metric-unit", dest="metricUnit")
    parser.add_argument("--short-title", dest="shortTitle")
    for name in ("current", "total", "percent", "eta", "value", "elapsed"):
        parser.add_argument("--" + name, type=float)
    parser.add_argument("--steps", nargs="+", help="Ordered stage labels")
    parser.add_argument("--step", type=int, help="Current stage, starting at 1")
    parser.add_argument("--focus", action="store_true", help="Suggest a featured process")
    parser.add_argument("--replace", action="store_true", help="Reset measurements when switching phases")
    parser.add_argument("--clear-eta", action="store_true")
    args = parser.parse_args()
    path = args.store or progress_path(args.file)
    target = dict(file=args.file, store=args.store, session=args.session, receiver=args.receiver,
                  background=not args.no_background)
    options = dict(replace=args.replace, focus=args.focus, clear_eta=args.clear_eta)
    try:
        if (args.url is not None or args.device_name is not None) and args.login is None:
            parser.error("--url and --device-name require --login")
        if args.project is not None and args.default is None:
            parser.error("--project requires --default")
        if args.wait and not args.sync:
            parser.error("--wait requires --sync")
        if (args.login is not None or args.default is not None or args.sync
                or args.status_sync or args.worker is not None):
            if not args.store or args.id or args.stream or args.run is not None or args.watch_pid is not None:
                parser.error("Use a store command with --store and without a task")
            from progress_sync import manage_store
            return manage_store(args)
        if args.id is None:
            parser.error("A task ID is required")
        patch = cli_patch(args)
        if args.run is not None or args.watch_pid is not None:
            return _monitor(args.id, patch, dict(**target, **options), args.run, args.watch_pid)
        if not args.stream or patch:
            report(args.id, **target, **options, **patch)
            options = {}
        if not args.stream:
            print(f"{args.id} -> {path}")
            return
        errors = False
        for line_num, line in enumerate(stream_lines(sys.stdin.buffer), 1):
            if not line.strip():
                continue
            try:
                report(args.id, **target, **options, **parse_patch(line))
                options = {}
            except (ValueError, RecursionError) as err:
                print(f"Line {line_num}: {err}", file=sys.stderr)
                errors = True
        if errors:
            parser.exit(2)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as err:
        parser.error(str(err))


if __name__ == "__main__":
    sys.exit(main())
