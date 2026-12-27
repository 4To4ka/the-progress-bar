"""Opt-in writer pairing and delivery of complete, monotonically versioned snapshots."""
import contextlib
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit
import uuid

import progress
import progress_store as store


def base_url(value):
    """Only an explicitly paired origin can receive credentials or task data."""
    if (not value or len(value) > 2048 or not value.isprintable()
            or any(c.isspace() for c in value) or "\\" in value):
        raise ValueError("Invalid server URL")
    parts = urlsplit(value)
    try:
        loopback = ipaddress.ip_address(parts.hostname or "").is_loopback
    except ValueError:
        loopback = parts.hostname == "localhost"
    if (not parts.hostname or parts.username is not None or parts.query or parts.fragment or
            parts.port == 0 or
            (parts.scheme != "https" and not (loopback and parts.scheme == "http"))):
        raise ValueError("Use HTTPS without credentials or a loopback HTTP address for development")
    return value.rstrip("/")


def _request(url, route, payload, token=None, timeout=6):
    parts = urlsplit(base_url(url))
    client = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    # http.client does not follow redirects. Never forward a bearer to another origin.
    with contextlib.closing(client(parts.hostname, parts.port, timeout=timeout)) as conn:
        conn.request("PUT" if token else "POST", parts.path + route, store.encode(payload).encode(), headers)
        res = conn.getresponse()
        if res.status != 200:
            return res.status, {}
        raw = res.read(65537)
        if len(raw) > 65536:
            raise ValueError("Unexpected server response")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Malformed server reply")
        return res.status, data


def _protect(data, decrypt=False):
    """Bind the Windows credential to the current user. Unix uses owner-only file permissions."""
    if os.name != "nt":
        return data
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    source = ctypes.create_string_buffer(data)
    plain = Blob(len(data), ctypes.cast(source, ctypes.c_void_p))
    result = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not function(ctypes.byref(plain), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError("Credential store unavailable")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def _key_path(path, key_id):
    return Path(str(path) + ".keys") / uuid.UUID(key_id).hex


def _persist_profile(path, name, url, label, grant):
    device, owner, token = (grant.get(key) for key in ("deviceId", "ownerId", "token"))
    for value, limit in ((device, 128), (owner, 128), (token, 4096)):
        progress.text(value, limit, "credential")
    if (not token.isascii() or not token.isprintable() or
            any(":" in value or not value.isprintable() for value in (owner, device))):
        raise ValueError("Invalid server credential")
    key_id = uuid.uuid4().hex
    dest = _key_path(path, key_id)
    dest.parent.mkdir(mode=0o700, exist_ok=True)
    # Bind the secret to the origin and account as well as the profile. A modified
    # database entry cannot direct a saved token at a different server.
    sealed = _protect(store.encode([url, owner, device, token]).encode())
    with os.fdopen(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(sealed)
    try:
        with store.transaction(path) as db:
            db.execute("INSERT INTO profiles VALUES (?,?,?,?,?,?)", (name, url, owner, device, label, key_id))
            db.execute("INSERT INTO outbox (profile) VALUES (?)", (name,))
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def _credential(path, profile):
    data = _protect(_key_path(path, profile["key_id"]).read_bytes(), decrypt=True)
    url, owner, device, token = json.loads(data)
    if (url, owner, device) != (profile["url"], profile["owner_id"], profile["device_id"]):
        raise ValueError("Profile registration changed")
    return token


def pair(path, name, url, label):
    url = base_url(url)
    if not progress.ID.fullmatch(name) or name == store.LOCAL:
        raise ValueError("Choose a profile name with 1–48 letters, digits, hyphens or underscores")
    progress.text(label, 64, "device name")
    with store.transaction(path) as db:
        if db.execute("SELECT 1 FROM profiles WHERE name=?", (name,)).fetchone():
            raise ValueError("Use a new name. Existing registrations stay bound to their runs.")
    status, code = _request(url, "/v1/device/code", {"role": "writer", "name": label})
    if status != 200:
        raise ValueError(f"Device pairing unavailable (HTTP {status})")
    uri = code.get("verificationUri")
    progress.text(uri, 2048, "verification URI")
    verification = urlsplit(uri)
    origin = urlsplit(url)
    if (verification.scheme, verification.netloc) != (origin.scheme, origin.netloc) or not uri.isprintable():
        raise ValueError("Verification URL does not match the paired server")
    for field in ("userCode", "deviceCode"):
        progress.text(code.get(field), 1024, field)
        if not code[field].isprintable():
            raise ValueError("Invalid pairing response")
    interval, lifetime = code["interval"], code["expiresIn"]
    if not progress.number(interval) or interval < 0 or not progress.number(lifetime) or lifetime <= 0:
        raise ValueError("Invalid pairing interval")
    print(f"Open {uri} and enter {code['userCode']}", flush=True)
    until = time.monotonic() + lifetime
    while time.monotonic() < until:
        time.sleep(max(.1, interval))
        if time.monotonic() >= until:
            break
        status, grant = _request(url, "/v1/device/token", {"deviceCode": code["deviceCode"]})
        if status == 200:
            _persist_profile(path, name, url, label, grant)
            print(f"Paired writer {name}. Select it with --receiver or --default.")
            return
        if status != 202:
            raise ValueError(f"Device pairing declined (HTTP {status})")
    raise ValueError("Device pairing expired")


def _deliver(path, receiver, timeout):
    """Capture a consistent generation, release SQLite, then do network I/O."""
    with store.transaction(path) as db:
        store._prune(db, time.time())
        registration = store.profile(db, receiver)
        generation = db.execute("SELECT generation FROM outbox WHERE profile=?", (receiver,)).fetchone()[0]
        tasks = [json.loads(row[0]) for row in db.execute(
            "SELECT task_json FROM runs WHERE profile=? ORDER BY rowid", (receiver,))]
    for task in tasks:
        del task["serverUrl"], task["ownerId"]
        task.setdefault("status", "running")
    blocked, error = False, None
    try:
        token = _credential(path, registration)
    except (OSError, ValueError, TypeError):
        blocked, error = True, "credential unavailable"
    if not error:
        route = "/v1/devices/" + quote(registration["device_id"], safe="") + "/snapshot"
        body = {"generation": generation, "tasks": tasks, "sentAt": time.time()}
        try:
            status, reply = _request(registration["url"], route, body, token, timeout)
            if status != 200:
                error = f"HTTP {status}"
                blocked = status in (401, 403)
            elif type(reply.get("generation")) is not int or reply["generation"] < generation:
                error = "generation not acknowledged"
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            error = "server unreachable or invalid response"
    with store.transaction(path) as db:
        if error:
            failures = db.execute("SELECT failures FROM outbox WHERE profile=?", (receiver,)).fetchone()[0]
            retry_at = time.time() + 2 ** min(failures, 5)
            db.execute("""UPDATE outbox SET error=?,blocked=?,retry_at=?,failures=failures+1
                          WHERE profile=? AND acked<?""", (error, int(blocked), retry_at, receiver, generation))
        else:
            # An ACK for N never clears pending generation N+1.
            db.execute("""UPDATE outbox SET acked=MAX(acked,?),error=NULL,failures=0,retry_at=0
                          WHERE profile=?""", (generation, receiver))


def _claim(db):
    worker = uuid.uuid4().hex
    if db.execute("""UPDATE settings SET worker=?,lease_until=?
                     WHERE worker IS NULL OR lease_until<=?""", (worker, time.time()+30, time.time())).rowcount:
        return worker
    return None


def _release(db, worker):
    db.execute("UPDATE settings SET worker=NULL,lease_until=0 WHERE worker=?", (worker,))


def wake(path):
    """Start at most one independent, short lived sender for this store."""
    try:
        with store.transaction(path) as db:
            worker = _claim(db)
        if not worker:
            return
        try:
            args = [sys.executable, "-EsB", str(Path(__file__).with_name("progress.py").resolve()),
                    "--store", str(Path(path).resolve()), "--worker", worker]
            flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, cwd=Path(path).resolve().parent, **flags)
        except OSError:
            with store.transaction(path) as db:
                _release(db, worker)
            raise
    except OSError:
        print("Saved locally. Run --sync to retry delivery.", file=sys.stderr)


def _drain(path, worker, deadline=None, once=False):
    attempted = set()
    try:
        while True:
            with store.transaction(path) as db:
                now = time.time()
                if not db.execute("UPDATE settings SET lease_until=? WHERE worker=?",
                                  (now+30, worker)).rowcount:
                    return
                expired = store._prune(db, now)
                pending = db.execute("""SELECT profile,retry_at FROM outbox
                             WHERE generation>acked AND blocked=0 ORDER BY retry_at,profile""").fetchall()
                next_row = next((r for r in pending if not once or r[0] not in attempted), None)
                if not next_row:
                    # Release in the same transaction as the empty-queue decision, so
                    # a publisher racing with shutdown always starts a replacement.
                    _release(db, worker)
            if expired:
                store.export_if_possible(path)
            if not next_row:
                return
            remaining = 6 if deadline is None else deadline - time.monotonic()
            if remaining <= 0:
                return
            name, retry_at = next_row
            if retry_at > now:
                time.sleep(min(5, remaining, retry_at-now))
                continue
            _deliver(path, name, timeout=min(6, remaining))
            attempted.add(name)
    finally:
        with store.transaction(path) as db:
            _release(db, worker)


def show_status(path):
    with store.transaction(path) as db:
        rows = db.execute("SELECT * FROM outbox ORDER BY profile").fetchall()
    if not rows:
        print("Local only. No writer profiles.")
    pending = False
    for row in rows:
        state = "up to date"
        if row["generation"] > row["acked"]:
            pending = True
            state = "access paused" if row["blocked"] else "pending"
            if row["error"]:
                state += f" ({row['error']})"
        print(f"{row['profile']}: {state}")
    return pending


def sync(path, wait):
    if not math.isfinite(wait) or wait < 0:
        raise ValueError("--wait must be a nonnegative number of seconds")
    deadline = time.monotonic()+wait if wait else None
    # Reconcile even when the last update was previously acknowledged.
    with store.transaction(path) as db:
        db.execute("""UPDATE outbox SET generation=MAX(generation,acked+1),retry_at=0
                      WHERE blocked=0""")
    while True:
        with store.transaction(path) as db:
            if not db.execute("SELECT 1 FROM outbox WHERE generation>acked AND blocked=0").fetchone():
                break
            worker = _claim(db)
        if worker:
            _drain(path, worker, deadline, once=not wait)
            break
        if not wait or time.monotonic() >= deadline:
            break
        time.sleep(.1)
    return int(show_status(path))


def manage_store(args):
    path = args.store
    if args.worker is not None:
        _drain(path, args.worker)
    elif args.login is not None:
        try:
            pair(path, args.login, args.url, args.device_name or store.local_name())
        except http.client.HTTPException as exc:
            raise ValueError("Could not pair with this server") from exc
    elif args.default is not None:
        store.set_default(path, args.default, args.project)
        print(f"Default receiver: {args.default}")
    else:
        store.export_if_possible(path)
        if args.status_sync:
            show_status(path)
        else:
            return sync(path, args.wait)
    return 0
