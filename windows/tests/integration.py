"""Loopback smoke test for the real CLI, HTTP service and a desktop reader.

Run after building ProgressBar.Core.Tests (Debug) with a Python environment
containing the server dependencies. Pass --reader PATH for a standalone client test executable.
No existing profiles or accounts are used.
"""
import contextlib
import http.client
import os
from pathlib import Path
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from server.app import create_app


@contextlib.contextmanager
def process(args):
    with subprocess.Popen(args, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as child:
        timeout = threading.Timer(45, child.kill)
        timeout.start()
        try:
            yield child
            child.wait(timeout=10)
            if child.returncode:
                raise RuntimeError(f"Child failed with exit code {child.returncode}")
        finally:
            timeout.cancel()
            if child.poll() is None:
                child.kill()


def exercise(url, port, password, database, reader):
    cli = [sys.executable, "-B", "progress.py", "--store", str(database)]
    second = [*cli[:-1], str(database.with_name("second.db"))]

    def publish(*args):
        subprocess.run(cli + list(args), cwd=ROOT, check=True, timeout=15)

    def approve(code):
        if not code:
            raise RuntimeError("Pairing did not produce a code")
        form = urllib.parse.urlencode(dict(username="demo", password=password, code=code, approve="yes"))
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
            conn.request("POST", "/activate", form,
                         {"Content-Type": "application/x-www-form-urlencoded", "Origin": url})
            if conn.getresponse().status != 200:
                raise RuntimeError("Device could not be activated")

    pair = ["--login", "writer", "--url", url, "--device-name"]
    with process(cli + pair + ["Laptop"]) as first, process(second + pair + ["Desktop"]) as other:
        for writer in (first, other):
            line = writer.stdout.readline()
            if not line.startswith("Open "):
                raise RuntimeError("Could not request writer authorization")
            approve(line.split()[-1])

    # The second CLI has the same short ID and session but a separate device
    # registration. Reconciliation of the first should never purge this one.
    build = ["build", "--no-background", "--session", "a", "--receiver", "writer", "--title", "Build", "--percent"]
    subprocess.run(second + build + ["15"], cwd=ROOT, timeout=15, check=True)
    subprocess.run(second + ["--sync", "--wait", "10"], cwd=ROOT, timeout=15, check=True)
    publish(*build, "40")
    publish("--sync", "--wait", "10")

    with process([*reader, "--integration", url, str(database)]) as client:
        def expect(message):
            if client.stdout.readline().strip() != message:
                raise RuntimeError("Desktop reader failed before " + message)

        approve(client.stdout.readline().strip())
        expect("next")
        publish("build", "--no-background", "--session", "a", "--percent", "70")
        print("ready", file=client.stdin, flush=True)
        expect("next")
        publish("build", "--no-background", "--session", "a", "--status", "complete")
        publish("--sync", "--wait", "10")
        print("ready", file=client.stdin, flush=True)
        expect("next")
        # Age only our throwaway row. The next sync must send the empty set.
        with contextlib.closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE runs SET finished_at = finished_at - 901 WHERE finished_at IS NOT NULL")
        publish("--sync", "--wait", "10")
        print("ready", file=client.stdin, flush=True)
        expect("ok")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--reader":
        reader = [str(Path(sys.argv[2]).resolve())]
    else:
        dll = ROOT / "windows/ProgressBar.Core.Tests/bin/Debug/net8.0/ProgressBar.Core.Tests.dll"
        if not dll.is_file():
            raise SystemExit("Run dotnet build windows/ProgressBar.Core.Tests first")
        reader = ["dotnet", str(dll)]
    os.environ["PBAR_NO_BACKGROUND"] = "1"
    with socket.socket() as sock, tempfile.TemporaryDirectory(prefix="pbar-integration-") as directory:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        app = create_app(database_url="sqlite://", public_url=url, mode="personal")
        password = secrets.token_urlsafe(24)
        app.state.db.add_user("demo", password)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("Loopback service did not start")
                time.sleep(.05)
            exercise(url, port, password, Path(directory) / "progress.db", reader)
        finally:
            server.should_exit = True
            thread.join(10)
    print("Passed: two writers, CLI, SQLite, server, merged desktop readings, offline progress, expiry and logout.")


if __name__ == "__main__":
    main()
