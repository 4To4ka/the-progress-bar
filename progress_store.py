"""Transactional local run state, per-writer delivery queue and bounded v1 export."""
import contextlib
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import time
import uuid

import progress


TTL = 15 * 60
LOCAL = "local"
SCHEMA_VERSION = 1
# One row per live or recently finished run. A receiver's unacknowledged
# generation points at its complete current set, including the empty set.
SCHEMA = (
    """CREATE TABLE settings (
        device_id TEXT, device_name TEXT, export_name TEXT, legacy INTEGER,
        worker TEXT, lease_until REAL DEFAULT 0)""",
    """CREATE TABLE profiles (
        name TEXT PRIMARY KEY, url TEXT NOT NULL, owner_id TEXT NOT NULL,
        device_id TEXT NOT NULL, device_name TEXT NOT NULL, key_id TEXT NOT NULL,
        UNIQUE (url, owner_id, device_id))""",
    """CREATE TABLE defaults (project TEXT PRIMARY KEY, profile TEXT NOT NULL)""",
    """CREATE TABLE outbox (
        profile TEXT PRIMARY KEY REFERENCES profiles(name),
        generation INTEGER NOT NULL DEFAULT 0, acked INTEGER NOT NULL DEFAULT 0,
        blocked INTEGER NOT NULL DEFAULT 0, error TEXT, retry_at REAL DEFAULT 0,
        failures INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE runs (
        run_id TEXT PRIMARY KEY, session TEXT NOT NULL, short_id TEXT NOT NULL,
        export_id TEXT NOT NULL UNIQUE, profile TEXT REFERENCES profiles(name),
        parent_run TEXT, finished_at REAL, observer REAL, focused INTEGER NOT NULL,
        legacy INTEGER NOT NULL DEFAULT 0, task_json TEXT NOT NULL,
        UNIQUE (session, short_id))""",
    "CREATE INDEX by_profile ON runs(profile)",
    "CREATE INDEX by_finish ON runs(finished_at)",
    "CREATE INDEX by_parent ON runs(parent_run)",
    f"""CREATE VIEW progress_feed AS
        SELECT task_json FROM runs
        WHERE finished_at IS NULL OR finished_at > (julianday('now') - 2440587.5) * 86400 - {TTL}""",
)
META = {"revision", "runId", "deviceId", "deviceName", "parentRunId", "focused",
        "finishedAt", "serverUrl", "ownerId"}


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def local_name():
    return socket.gethostname()[:64] or "This computer"


def _initialize(db, path):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version or db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
        raise ValueError("Unsupported database. Choose a Progress Bar store.")
    for statement in SCHEMA:
        db.execute(statement)
    # Do not take ownership of an old writer's file, even during an upgrade.
    candidate = path.with_suffix(".json")
    legacy = candidate.exists()
    if legacy:
        candidate = path.with_suffix(".managed.json")
        if candidate.exists():
            raise ValueError("The export path is already in use. Choose another database path.")
    db.execute("INSERT INTO settings (device_id,device_name,export_name,legacy) VALUES (?,?,?,?)",
               (uuid.uuid4().hex, local_name(), candidate.name, int(legacy)))
    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")


@contextlib.contextmanager
def transaction(path):
    path = Path(path)
    if path.suffix.lower() == ".json":
        raise ValueError("Use a database path for --store, not a JSON file")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass
    try:
        with contextlib.closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            # Serialize the read/modify/write sequence for concurrent agents.
            db.execute("BEGIN IMMEDIATE")
            _initialize(db, path)
            yield db
    except sqlite3.Error as exc:
        raise OSError(f"Could not access progress store: {exc}") from exc


def _project(path):
    return os.path.normcase(str(Path(path).resolve()))


def profile(db, name):
    if name == LOCAL:
        return None
    row = db.execute("SELECT * FROM profiles WHERE name=?", (name,)).fetchone()
    if row is None:
        raise ValueError("Unknown writer profile. Pair it with --login first.")
    return row


def set_default(path, receiver, project=None):
    if project is not None and not Path(project).is_dir():
        raise ValueError("--project must be a directory")
    with transaction(path) as db:
        profile(db, receiver)
        db.execute("INSERT OR REPLACE INTO defaults VALUES (?,?)",
                   (_project(project) if project else "", receiver))


def _default(db):
    defaults = dict(db.execute("SELECT project, profile FROM defaults"))
    if defaults:
        cwd = Path.cwd().resolve()
        for folder in (cwd, *cwd.parents):
            key = os.path.normcase(str(folder))
            if key in defaults:
                return defaults[key]
    return defaults.get("", LOCAL)


def _dirty(db, name):
    if name:
        db.execute("UPDATE outbox SET generation=generation+1 WHERE profile=?", (name,))


def _revise(db, row, *, unfocus=False, detach=False):
    task = json.loads(row["task_json"])
    task["revision"] += 1
    if unfocus:
        task["focused"] = False
    if detach:
        task.pop("parent", None)
        task.pop("parentRunId", None)
    db.execute("UPDATE runs SET task_json=?,focused=?,parent_run=? WHERE run_id=?",
               (encode(task), int(task["focused"]), task.get("parentRunId"), task["runId"]))
    _dirty(db, row["profile"])


def _prune(db, now):
    cutoff = now - TTL
    for row in db.execute("""SELECT * FROM runs WHERE parent_run IN
            (SELECT run_id FROM runs WHERE finished_at<=?)""", (cutoff,)).fetchall():
        _revise(db, row, detach=True)
    for row in db.execute("SELECT DISTINCT profile FROM runs WHERE finished_at<=?", (cutoff,)):
        _dirty(db, row["profile"])
    return db.execute("DELETE FROM runs WHERE finished_at<=?", (cutoff,)).rowcount > 0


def _raw(row):
    task = json.loads(row["task_json"])
    for key in META:
        task.pop(key, None)
    if row["observer"] is not None:
        task["watchStartedAt"] = row["observer"]
    return task


def _find(db, session, id):
    return db.execute("SELECT * FROM runs WHERE session=? AND short_id=?", (session, id)).fetchone()


def _finished(task):
    if "status" in task:
        return task["status"] in ("failed", "complete")
    return (task.get("percent") == 100 or
            ("percent" not in task and "total" in task and task.get("current") == task["total"]))


def _save_run(db, session, row, raw, selected, focused, now, legacy=False):
    run_id = row["run_id"] if row else uuid.uuid4().hex
    export_id = row["export_id"] if row else raw["id"]
    if not row and db.execute("SELECT 1 FROM runs WHERE export_id=?", (export_id,)).fetchone():
        export_id = export_id[:15] + "_" + run_id
    name = selected["name"] if selected else None
    device = selected or db.execute("SELECT * FROM settings").fetchone()
    task = dict(raw)
    observer = task.pop("watchStartedAt", None)
    task.update(runId=run_id, focused=focused, deviceId=device["device_id"], deviceName=device["device_name"],
                revision=json.loads(row["task_json"])["revision"] + 1 if row else 1)
    if selected:
        task.update(serverUrl=selected["url"], ownerId=selected["owner_id"])
    if "parent" in raw:
        parent = _find(db, session, raw["parent"])
        if (not parent or parent["parent_run"] or parent["run_id"] == run_id or
                db.execute("SELECT 1 FROM runs WHERE parent_run=?", (run_id,)).fetchone()):
            raise ValueError("A subtask needs a top-level parent in the same session")
        if name != parent["profile"]:
            raise ValueError("A subtask must have the same receiver as its parent")
        task["parentRunId"] = parent["run_id"]
    if _finished(task):
        task.setdefault("status", "complete")
        task["finishedAt"] = (row["finished_at"] if row and row["finished_at"] is not None
                              else task.get("updatedAt", now))
    payload = encode(task)
    if len(payload.encode()) > progress.MAX_BYTES:
        raise ValueError("A task in the local feed cannot exceed 512 KiB")
    if focused:
        for old in db.execute("SELECT * FROM runs WHERE focused=1 AND run_id<>?", (run_id,)).fetchall():
            _revise(db, old, unfocus=True)
    db.execute("""INSERT INTO runs
                (run_id,session,short_id,export_id,profile,parent_run,finished_at,observer,focused,legacy,task_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(run_id) DO UPDATE SET parent_run=excluded.parent_run,
                finished_at=excluded.finished_at, observer=excluded.observer, focused=excluded.focused,
                legacy=excluded.legacy, task_json=excluded.task_json""",
               (run_id, session, raw["id"], export_id, name, task.get("parentRunId"),
                task.get("finishedAt"), observer, int(focused), int(legacy), payload))
    _dirty(db, name)
    return task


def _refresh_legacy(db, path, now):
    """Mirror an old installation locally while a pre-upgrade observer is active."""
    if not db.execute("SELECT legacy FROM settings").fetchone()[0]:
        return
    source = path.with_suffix(".json")
    try:
        modified = source.stat().st_mtime
        old = progress.load_snapshot(source)
    except FileNotFoundError:
        return
    except (OSError, ValueError, RecursionError):
        print("Previous snapshot unreadable. Keeping existing runs.", file=sys.stderr)
        return
    for task in sorted(old["tasks"], key=lambda t: "parent" in t):
        if _finished(task) and task.get("updatedAt", modified) <= now - TTL:
            continue
        row = _find(db, "", task["id"])
        if row and not row["legacy"]:
            continue
        task = {k: v for k, v in task.items() if k not in META}
        if _finished(task):
            task.setdefault("status", "complete")
            task.setdefault("updatedAt", modified)
        if "parent" in task and not _find(db, "", task["parent"]):
            task.pop("parent")
        if row and _raw(row) == task:
            continue
        _save_run(db, "", row, task, None, old.get("featured") == task["id"], now, legacy=True)


def _snapshot(db):
    rows = db.execute("""SELECT * FROM runs ORDER BY finished_at IS NOT NULL,
                         finished_at DESC, rowid LIMIT 101""").fetchall()
    ids = {row["run_id"]: row["export_id"] for row in rows}
    snapshot = {"version": 1, "tasks": []}
    # Reserve space for a 48-character featured key and separators.
    size = len(encode(snapshot)) + 65
    omitted = False
    for row in rows:
        task = _raw(row)
        task["id"] = row["export_id"]
        if row["finished_at"] is not None:
            task["finishedAt"] = row["finished_at"]
        parent = ids.get(row["parent_run"])
        if parent:
            task["parent"] = parent
        else:
            task.pop("parent", None)
        size_needed = len(encode(task).encode()) + 1
        if size + size_needed > progress.MAX_BYTES or len(snapshot["tasks"]) >= 100:
            omitted = True
            continue
        size += size_needed
        snapshot["tasks"].append(task)
        if row["focused"]:
            snapshot["featured"] = task["id"]
    included = {task["id"] for task in snapshot["tasks"]}
    for task in snapshot["tasks"]:
        if task.get("parent") not in included:
            task.pop("parent", None)
    return snapshot, omitted


def refresh_export(path):
    """Rebuild from the latest committed state. Never queue a measurement twice on export failure."""
    path = Path(path)
    with transaction(path) as db:
        name = db.execute("SELECT export_name FROM settings").fetchone()[0]
    dest = path.with_name(name)
    if dest not in (path.with_suffix(".json"), path.with_suffix(".managed.json")):
        raise ValueError("Invalid snapshot destination")
    with progress.locked(dest):
        with transaction(path) as db:
            now = time.time()
            _refresh_legacy(db, path, now)
            _prune(db, now)
            snapshot, omitted = _snapshot(db)
        progress.save(dest, snapshot)
    if omitted:
        print("Limited JSON export (100 tasks or 512 KiB). The full list is in SQLite.", file=sys.stderr)
    return dest


def export_if_possible(path):
    """A missing or locked compatibility file must not block network delivery."""
    try:
        refresh_export(path)
    except (OSError, ValueError):
        print("Saved in SQLite. Could not refresh the JSON export.", file=sys.stderr)


def publish(path, id, fields, *, session, receiver, focus, background, **options):
    path = Path(path)
    session = session if session is not None else os.environ.get("PBAR_SESSION", "")
    if session != "":
        progress.text(session, 128, "session")
    if not isinstance(id, str) or not progress.ID.fullmatch(id):
        raise ValueError("Invalid task ID")
    with transaction(path) as db:
        now = time.time()
        _refresh_legacy(db, path, now)
        _prune(db, now)
        row = _find(db, session, id)
        previous = _raw(row) if row else None
        raw = progress.apply_update(id, previous, fields, now=now, **options)
        if raw is None:
            return None
        if row:
            name = row["profile"] or LOCAL
            if receiver is not None and receiver != name:
                raise ValueError("This run already has a receiver. Use a new ID or session.")
            if row["finished_at"] is not None and not _finished(raw):
                raise ValueError("Finished run. Use a new ID or session.")
        else:
            parent = _find(db, session, raw["parent"]) if "parent" in raw else None
            name = receiver if receiver is not None else (
                (parent["profile"] or LOCAL) if parent else _default(db))
        focused = bool(focus or (row and row["focused"]))
        saved = _save_run(db, session, row, raw, profile(db, name), focused, now)
        pending = db.execute("SELECT 1 FROM outbox WHERE acked<generation AND blocked=0").fetchone()
    export_if_possible(path)
    if pending and background and os.environ.get("PBAR_NO_BACKGROUND") != "1":
        from progress_sync import wake
        wake(path)
    return raw | {k: saved[k] for k in ("runId", "revision", "parentRunId", "finishedAt") if k in saved}
