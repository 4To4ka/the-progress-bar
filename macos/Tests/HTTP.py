"""Exercise the native reader against a temporary loopback source."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import sys
import threading


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, body=None, **headers):
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.path != "/v1/snapshot" or self.headers.get("Authorization") != "Bearer sample":
            return self.send(400)
        self.server.calls += 1
        if self.server.calls == 1:
            task = dict(id="read", title="Read", deviceId="mac", runId="sample", revision=2, percent=61)
            return self.send(200, dict(version=1, tasks=[task]), ETag='"original"')
        if self.headers.get("If-None-Match") != '"original"':
            return self.send(400)
        self.send({2: 304, 3: 503, 4: 304, 5: 403}[self.server.calls])

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if payload.get("role") != "reader":
            return self.send(400)
        if self.path == "/redirect/v1/device/code":
            return self.send(307, Location="/v1/device/code")
        self.send(200, dict(userCode="TEST", deviceCode="sample", expiresIn=60, interval=1,
                            verificationUri="https://another.example/activate"))


with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
    server.calls = 0
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        address = f"http://127.0.0.1:{server.server_port}"
        subprocess.run([sys.argv[1], "--http", address], check=True, timeout=20)
        assert server.calls == 5
    finally:
        server.shutdown()
        thread.join()
