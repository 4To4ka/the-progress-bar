"""Exercise the API through ASGI, including both browser forms and all wire roles."""
from concurrent.futures import ThreadPoolExecutor
import uuid

from fastapi.testclient import TestClient
import pytest

from server.app import create_app
from server.snapshots import TTL

PW = "sample-not-a-real-password"
NOW = 1_798_308_000


@pytest.fixture
def api(url):
    app = create_app(database_url=url, mode="cloud", clock=lambda: app.state.now)
    app.state.now = NOW
    app.state.db.add_user("alice", PW)
    with TestClient(app) as client:
        yield client


def code(client, role, name="PC"):
    response = client.post("/v1/device/code", json={"name": name, "role": role})
    assert response.status_code == 200
    return response.json()


def grant(client, role, owner="alice", name="PC"):
    request = code(client, role, name)
    form = {"username": owner, "password": PW, "code": request["userCode"], "approve": "yes"}
    assert client.post("/activate", data=form).status_code == 200
    response = client.post("/v1/device/token", json={"deviceCode": request["deviceCode"]})
    assert response.status_code == 200
    device = response.json()
    device["headers"] = {"Authorization": f"Bearer {device['token']}"}
    return device


def task(**values):
    return {"id": "build", "title": "Сборка", "runId": uuid.uuid4().hex, "revision": 1,
            "updatedAt": NOW, "percent": 30, **values}


def publish(api, writer, generation, tasks, **extra):
    return api.put(f"/v1/devices/{writer['deviceId']}/snapshot", headers=writer["headers"],
                   json={"generation": generation, "tasks": tasks, **extra})


def single(api, writer, generation, run):
    return api.put(f"/v1/runs/{run['runId']}", headers=writer["headers"],
                   json={"generation": generation, "task": run})


def read(api, reader, **headers):
    return api.get("/v1/snapshot", headers={**reader["headers"], **headers})


def test_personal_installation(url):
    app = create_app(database_url=url, mode="personal")
    app.state.db.add_user("alice", PW)
    with pytest.raises(ValueError):
        app.state.db.add_user("bob", PW)
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert read(client, grant(client, "reader")).json() == {"version": 1, "tasks": []}
    with pytest.raises(ValueError):
        create_app(database_url=url, public_url="http://example.org")


def test_activation_expiry_and_one_time_redemption(api):
    pair = code(api, "writer", "<device>")
    check = {"deviceCode": pair["deviceCode"]}
    assert api.post("/v1/device/token", json=check).status_code == 202
    assert api.get("/activate").status_code == 200
    response = api.post("/activate", data={"code": pair["userCode"]})
    assert "&lt;device&gt;" in response.text and "<device>" not in response.text
    assert "отправлять" in response.text
    form = {"username": "alice", "password": PW, "code": pair["userCode"], "approve": "yes"}
    assert api.post("/activate", data=form, headers={"Origin": "https://example.org"}).status_code == 403
    assert api.post("/activate", data={**form, "password": "no"}).status_code == 401
    assert api.post("/activate", data=form).status_code == 200
    with ThreadPoolExecutor() as pool:
        replies = pool.map(lambda _: api.post("/v1/device/token", json=check), range(2))
        assert sorted(response.status_code for response in replies) == [200, 400]
    expired = code(api, "reader")
    api.app.state.now += expired["expiresIn"]
    assert api.post("/activate", data={"code": expired["userCode"]}).status_code == 400
    assert api.post("/v1/device/token", json={"deviceCode": expired["deviceCode"]}).status_code == 400


def test_roles_owners_and_revocation(api):
    db = api.app.state.db
    db.add_user("bob", PW)
    reader = grant(api, "reader")
    writer = grant(api, "writer")
    bob = grant(api, "writer", "bob")
    bob_reader = grant(api, "reader", "bob")
    assert read(api, writer).status_code == 403
    assert api.get("/v1/snapshot").status_code == 401
    assert publish(api, reader, 1, []).status_code == 403
    assert publish(api, {**writer, "deviceId": bob["deviceId"]}, 1, []).status_code == 403
    run = task(deviceName="Spoofed", deviceId="wrong")
    assert publish(api, writer, 1, [run]).status_code == 200
    assert not read(api, bob_reader).json()["tasks"]
    assert publish(api, bob, 1, [dict(run, title="Another")]).status_code == 200
    actual, = read(api, reader).json()["tasks"]
    assert actual["title"] == "Сборка"
    assert (actual["deviceId"], actual["deviceName"]) == (writer["deviceId"], "PC")
    login = {"username": "alice", "password": PW}
    page = api.post("/devices", data=login)
    assert writer["deviceId"] in page.text and bob["deviceId"] not in page.text
    assert api.post("/devices", data={**login, "revoke": bob["deviceId"]}).status_code == 404
    assert api.post("/devices", data={**login, "revoke": writer["deviceId"]}).status_code == 200
    assert publish(api, writer, 2, []).status_code == 401
    assert read(api, reader).json()["tasks"] == []
    assert read(api, bob_reader).json()["tasks"][0]["title"] == "Another"


def test_reconciliation_and_duplicate_measurements(api):
    writer = grant(api, "writer")
    second = grant(api, "writer", name="Linux")
    reader = grant(api, "reader")
    run = task(metrics={"rate": {"value": 8, "history": [8, 8]}})
    assert single(api, writer, 4, run).json() == {"generation": 4}
    assert publish(api, second, 1, [task()]).status_code == 200
    assert publish(api, writer, 4, [run]).status_code == 200
    before = read(api, reader)
    tasks = before.json()["tasks"]
    assert len(tasks) == 2
    assert next(t for t in tasks if t["deviceName"] == "PC")["metrics"]["rate"]["history"] == [8, 8]
    assert single(api, writer, 5, dict(run, percent=90)).status_code == 409
    assert publish(api, writer, 3, []).json() == {"generation": 4}
    assert read(api, reader, **{"If-None-Match": before.headers["etag"]}).status_code == 304
    assert single(api, writer, 6, dict(run, revision=2, percent=75)).status_code == 200
    assert read(api, reader).headers["etag"] != before.headers["etag"]
    assert publish(api, writer, 7, []).status_code == 200
    assert publish(api, writer, 6, [run]).json() == {"generation": 7}
    assert single(api, writer, 6, dict(run, revision=999)).json() == {"generation": 7}
    assert single(api, writer, 7, dict(run, revision=999)).status_code == 409
    remaining, = read(api, reader).json()["tasks"]
    assert remaining["deviceId"] == second["deviceId"]


def test_logout_invalidates_only_one_credential_and_does_not_log_secrets(api, caplog):
    caplog.set_level("INFO")
    first, second = grant(api, "reader"), grant(api, "reader")
    writer = grant(api, "writer")
    run = task(note="Private test marker")
    assert publish(api, writer, 1, [run]).status_code == 200
    before = read(api, first)
    assert "no-store" in before.headers["cache-control"]
    assert api.delete("/v1/device", headers=first["headers"]).status_code == 204
    assert read(api, first, **{"If-None-Match": before.headers["etag"]}).status_code == 401
    assert read(api, second).json()["tasks"][0]["note"] == run["note"]
    invalid = publish(api, writer, True, [run])
    assert invalid.status_code == 422 and run["note"] not in invalid.text
    assert api.delete("/v1/device", headers=writer["headers"]).status_code == 204
    assert read(api, second).json()["tasks"] == []
    assert publish(api, writer, 2, [run]).status_code == 401
    for private in [PW, run["note"], writer["token"], first["token"], second["token"]]:
        assert private not in caplog.text


def test_time_skew_expiry_and_missing_parent(api):
    writer = grant(api, "writer")
    reader = grant(api, "reader")
    ahead = NOW + 7200
    done = task(status="complete", updatedAt=ahead - 300, finishedAt=ahead - 300)
    child = task(id="test", parent=done["id"], parentRunId=done["runId"], updatedAt=ahead)
    assert publish(api, writer, 1, [done, child], sentAt=ahead).status_code == 200
    before = read(api, reader)
    tasks = before.json()["tasks"]
    assert next(t for t in tasks if t["id"] == "build")["finishedAt"] == NOW - 300
    assert next(t for t in tasks if t["id"] == "test")["parentRunId"] == done["runId"]
    api.app.state.now += 60
    assert publish(api, writer, 1, [done, child], sentAt=ahead).status_code == 200
    api.app.state.now = NOW + TTL - 300
    after = read(api, reader, **{"If-None-Match": before.headers["etag"]})
    remaining, = after.json()["tasks"]
    assert remaining["id"] == "test"
    assert "parentRunId" not in remaining and "parent" not in remaining
    assert after.headers["etag"] != before.headers["etag"]
    api.app.state.db.expire(api.app.state.now)
    assert read(api, reader).json()["tasks"] == [remaining]


def test_invalid_snapshot_cannot_erase_existing_data(api):
    writer = grant(api, "writer")
    reader = grant(api, "reader")
    run = task()
    assert publish(api, writer, 1, [run]).status_code == 200
    for bad in ([run, run], [task(percent=101)], [task(revision=True)], [task(watchStartedAt=5)],
                [task(metrics={"speed": {"value": "NaN"}})], [task(cmd="not allowed")]):
        assert publish(api, writer, 2, bad).status_code == 422
    assert publish(api, writer, 2, [task()] * 1025).status_code == 422
    assert api.post("/v1/device/code", content=b"a" * 8193).status_code == 413
    assert read(api, reader).json()["tasks"][0]["runId"] == run["runId"]


def test_concurrent_delivery_is_serialized(api):
    writer, reader = grant(api, "writer"), grant(api, "reader")
    run = task()
    def send(n):
        return single(api, writer, n, dict(run, revision=n, percent=n)).status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(status == 200 for status in pool.map(send, range(1, 21)))
    assert read(api, reader).json()["tasks"][0]["revision"] == 20
