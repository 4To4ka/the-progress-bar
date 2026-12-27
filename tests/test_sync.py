"""Exercise device pairing, queue recovery and ACK ordering without external connections."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import progress
import progress_store as store
import progress_sync as sync


class Sync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "progress.db"
        env = patch.dict(os.environ, PBAR_NO_BACKGROUND="1", PBAR_SESSION="")
        env.start()
        self.addCleanup(env.stop)
        self.requests = []
        mock = patch("progress_sync._request", side_effect=self.request)
        self.request_mock = mock.start()
        self.addCleanup(mock.stop)
        self.stdout = StringIO()
        redirect = redirect_stdout(self.stdout)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.register("first")

    def register(self, profile):
        sync._persist_profile(self.path, profile, f"https://{profile}.invalid", "Laptop",
                              dict(deviceId=f"writer-{profile}", ownerId="owner", token="dummy-credential"))

    def request(self, url, route, body, token, timeout):
        self.assertEqual(token, "dummy-credential")
        self.requests.append((url, route, body))
        return 200, {"generation": body["generation"]}

    def publish(self, id="build", **fields):
        return progress.report(id, store=self.path, **fields)

    def test_pairing_origin_and_credential_binding(self):
        code = dict(deviceCode="private-code", userCode="code-for-user", interval=1,
                    expiresIn=120, verificationUri="https://paired.invalid/activate")
        grant = dict(deviceId="registered-id", ownerId="registered-owner", token="dummy-credential")
        with patch("time.sleep"):
            self.request_mock.side_effect = [(200, code), (202, {}), (200, grant)]
            sync.pair(self.path, "mine", "https://paired.invalid/", "Laptop")
        self.assertIn("code-for-user", self.stdout.getvalue())
        self.assertNotIn("private-code", self.stdout.getvalue())
        self.assertNotIn("dummy-credential", self.stdout.getvalue())
        self.publish(title="Build", receiver="mine")
        self.assertNotIn(b"dummy-credential", self.path.read_bytes())
        self.assertNotIn(b"dummy-credential", self.path.with_suffix(".json").read_bytes())
        with store.transaction(self.path) as db:
            profile = dict(store.profile(db, "mine"))
        self.assertEqual(sync._credential(self.path, profile), "dummy-credential")
        with self.assertRaises(ValueError):
            sync._credential(self.path, dict(profile, url="https://other.invalid"))
        with self.assertRaises(ValueError):
            sync.pair(self.path, "mine", "https://paired.invalid", "Laptop")
        for value in ("http://example.org", "https://token@host", "http://localhost.example",
                      "https://example.test/?token=secret", "file:///tmp", "https://user:pw@example.net"):
            with self.assertRaises(ValueError):
                sync.base_url(value)
        self.assertEqual(sync.base_url("http://127.0.0.1:8080/"), "http://127.0.0.1:8080")

    def test_scope_and_binding_persist_through_changes(self):
        self.register("second")
        self.publish("offline", title="Local")
        store.set_default(self.path, "first")
        self.publish("device", title="Default")
        store.set_default(self.path, "second", Path.cwd())
        self.publish("project", title="Work")
        self.publish("explicit", receiver="first", title="Run")
        self.publish("override", receiver="local", title="Private")
        self.publish("device", percent=52)
        self.publish("child", title="Part", parent="device")
        self.publish("offline", percent=58)
        with self.assertRaises(ValueError):
            self.publish("device", receiver="second", percent=88)
        self.assertEqual(sync.sync(self.path, 0), 0)
        by_url = {url: body["tasks"] for url, route, body in self.requests}
        self.assertEqual([t["id"] for t in by_url["https://first.invalid"]], ["device", "explicit", "child"])
        self.assertEqual([t["id"] for t in by_url["https://second.invalid"]], ["project"])
        self.assertEqual(by_url["https://first.invalid"][0]["percent"], 52)

    def test_lost_ack_duplicate_values_and_expiry_reconcile(self):
        now = time.time()
        store.set_default(self.path, "first")
        with patch("time.time", return_value=now):
            self.publish(title="Build", percent=30)
            self.assertEqual(sync.sync(self.path, 0), 0)
            self.publish(metrics={"rate": 12}, percent=70)
            self.publish(metrics={"rate": 12}, percent=100)
            self.request_mock.side_effect = OSError("no route")
            self.assertEqual(sync.sync(self.path, 0), 1)
            self.request_mock.side_effect = self.request
            self.assertEqual(sync.sync(self.path, 0), 0)
            task, = self.requests[-1][-1]["tasks"]
            self.assertEqual(task["status"], "complete")
            self.assertEqual(task["finishedAt"], now)
            self.assertEqual(task["metrics"]["rate"]["history"], [12, 12])
            self.assertTrue({"watchStartedAt", "ownerId", "serverUrl"}.isdisjoint(task))
            self.assertEqual(task["revision"], 3)
        with patch("time.time", return_value=now+store.TTL):
            self.assertEqual(sync.sync(self.path, 0), 0)
            self.assertEqual(self.requests[-1][-1]["tasks"], [])
            self.assertGreater(self.requests[-1][-1]["generation"], self.requests[-2][-1]["generation"])

    def test_disconnect_before_completion_then_reconnect_after_expiry(self):
        self.publish(title="Compile", receiver="first", percent=30)
        sync.sync(self.path, 0)
        self.publish(status="failed")
        self.request_mock.side_effect = OSError()
        self.assertEqual(sync.sync(self.path, 0), 1)
        self.request_mock.side_effect = self.request
        with patch("time.time", return_value=time.time() + store.TTL + 1):
            self.assertEqual(sync.sync(self.path, 0), 0)
        self.assertEqual(self.requests[0][-1]["tasks"][0]["percent"], 30)
        self.assertEqual(self.requests[1][-1]["tasks"], [])

    def test_update_during_delivery_and_access_revocation(self):
        self.publish(title="Build", receiver="first")
        def concurrent(*args):
            self.publish(percent=72)
            return self.request(*args)
        self.request_mock.side_effect = concurrent
        # The acknowledged generation does not remove a newer write.
        self.assertEqual(sync.sync(self.path, 0), 1)
        with store.transaction(self.path) as db:
            gen, acked = db.execute("SELECT generation,acked FROM outbox").fetchone()
        self.assertGreater(gen, acked)
        self.request_mock.side_effect = self.request
        self.assertEqual(sync.sync(self.path, 0), 0)
        self.assertEqual(self.requests[-1][-1]["tasks"][0]["percent"], 72)
        self.request_mock.side_effect = [(401, {})]
        self.assertEqual(sync.sync(self.path, 0), 1)
        self.publish(percent=84)
        self.assertEqual(sync.sync(self.path, 0), 1)
        self.assertIn("access paused", self.stdout.getvalue())

    def test_queue_and_run_commit_together(self):
        self.publish(title="Build", receiver="first", value=7)
        with store.transaction(self.path) as db:
            before = list(db.execute("SELECT task_json FROM runs"))[0][0]
            db.execute("""CREATE TRIGGER reject_update BEFORE UPDATE ON outbox
                          BEGIN SELECT RAISE(ABORT, 'outbox failed'); END""")
        with self.assertRaises(OSError):
            self.publish(value=8)
        with store.transaction(self.path) as db:
            fresh = db.execute("SELECT task_json FROM runs").fetchone()[0]
        self.assertEqual(before, fresh)

    def test_background_sender_retries_then_releases_lease(self):
        with patch.dict(os.environ, PBAR_NO_BACKGROUND="0"), patch("subprocess.Popen") as launch:
            self.publish("local", title="Private", receiver="local")
            launch.assert_not_called()
            self.publish(title="Build", receiver="first", value=2)
            self.publish(value=2)
            launch.assert_called_once()
            worker = launch.call_args.args[0][-1]
        attempts = []
        def disconnected(*args):
            attempts.append(args[2])
            if len(attempts) == 1:
                raise TimeoutError
            return self.request(*args)
        self.request_mock.side_effect = disconnected
        sync._drain(self.path, worker)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["generation"], attempts[1]["generation"])
        self.assertEqual(attempts[0]["tasks"][0]["history"], [2, 2])
        with store.transaction(self.path) as db:
            self.assertIsNone(db.execute("SELECT worker FROM settings").fetchone()[0])

    def test_invalid_profiles_cannot_be_chosen_by_input_data(self):
        with self.assertRaises(ValueError):
            progress.parse_patch(json.dumps({"receiver": "first"}))
        with self.assertRaises(ValueError):
            self.publish(title="Unpaired", receiver="not-a-profile")
        with self.assertRaises(ValueError):
            self.publish(title="Untrusted", serverUrl="https://untrusted.invalid")
        self.request_mock.assert_not_called()
