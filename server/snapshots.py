"""Transport validation and idempotent replacement of a writer's current state."""
import json
import re
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, insert, or_, select, update

from progress import FIELDS, check_fields, number, update_metrics, validate

from .database import devices, digest, owners, runs

TTL = 15 * 60
MAX_TASKS = 1024
MAX_BODY = 8 * 1024 * 1024
MAX_TASK = 256 * 1024
COUNTER_MAX = 2 ** 63 - 1
UUID = re.compile(r"[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)
TIMES = ("startedAt", "updatedAt", "etaSetAt", "finishedAt")
ALLOWED = FIELDS | set(TIMES) | {
    "id", "runId", "revision", "deviceId", "deviceName", "parentRunId", "focused", "history",
}


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    generation: int = Field(ge=0, le=COUNTER_MAX)
    sentAt: float | None = Field(default=None, ge=0, le=253402300799)


class Snapshot(Batch):
    tasks: Annotated[list[dict], Field(max_length=MAX_TASKS)]


class Single(Batch):
    task: dict


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def authenticate(conn, authorization, role=None):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not 1 <= len(token) <= 256:
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    query = select(devices).where(devices.c.token_hash == digest(token))
    # A revoke waits for any request already authorized for this device to finish.
    device = conn.execute(query.with_for_update(read=role == "reader")).first()
    if not device:
        raise HTTPException(401, "Invalid device token", headers={"WWW-Authenticate": "Bearer"})
    if role and device.role != role:
        raise HTTPException(403, f"Requires a {role} token")
    return device


def disconnect(db, auth):
    with db.transaction() as conn:
        device = authenticate(conn, auth)
        conn.execute(delete(devices).where(devices.c.owner == device.owner, devices.c.id == device.id))


def validate_run(task):
    check_fields(task, ALLOWED, "task")
    if not UUID.fullmatch(task["runId"]) or "id" not in task:
        raise ValueError
    if type(task["revision"]) is not int or not 0 < task["revision"] <= COUNTER_MAX:
        raise ValueError
    if "parentRunId" in task:
        if not UUID.fullmatch(task["parentRunId"]) or task["parentRunId"] == task["runId"]:
            raise ValueError
    if type(task.get("focused", False)) is not bool:
        raise ValueError
    if "metrics" in task:
        update_metrics({}, task["metrics"])
    validate(task)
    terminal = task.get("status") in ("complete", "failed")
    if terminal and "finishedAt" not in task and "updatedAt" not in task:
        raise ValueError
    if not terminal and "finishedAt" in task:
        raise ValueError
    for key in TIMES:
        if key in task and (not number(task[key]) or not 0 <= task[key] <= 253402300799):
            raise ValueError


def prepare(tasks, device, now, sent_at):
    items = {}
    shift = now - sent_at if sent_at is not None else 0
    for raw in tasks:
        # A registered writer can only publish as itself.
        task = {**raw, "deviceName": device.name, "deviceId": device.id}
        try:
            validate_run(task)
            run_id = task["runId"]
            if run_id in items:
                raise ValueError
            # Compare the source payload *before* clock adjustment. Delivery delays
            # must never turn a retry into a new reading or extend its lifetime.
            fingerprint = digest(encode(task))
            for key in TIMES:
                if key in task:
                    task[key] = max(0, min(task[key] + shift, now))
            expires = None
            if task.get("status") in ("complete", "failed"):
                task.setdefault("finishedAt", task.get("updatedAt"))
                expires = task["finishedAt"] + TTL
            payload = encode(task)
            size = len(payload.encode())
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as error:
            raise HTTPException(422, "Invalid or duplicate task") from error
        if size > MAX_TASK:
            raise HTTPException(413, "A task exceeds 256 KiB")
        items[run_id] = dict(device=device.id, id=run_id, revision=task["revision"],
                             fingerprint=fingerprint, payload=payload, expires=expires, size=size)
    return items


def _check_quota(conn, device, items):
    # Serialize account-wide quota checks across the owner's different writers.
    conn.execute(select(owners.c.id).where(owners.c.id == device.owner).with_for_update())
    size = sum(item["size"] for item in items.values())
    if len(items) > MAX_TASKS or size > MAX_BODY:
        raise HTTPException(413, "Device snapshot limit exceeded")
    count, used = conn.execute(select(func.count(), func.sum(runs.c.size)).select_from(
        runs.join(devices)).where(devices.c.owner == device.owner, devices.c.id != device.id)).one()
    if count + len(items) > 2 * MAX_TASKS or (used or 0) + size > 2 * MAX_BODY:
        raise HTTPException(413, "Account snapshot limit exceeded")


def publish(db, auth, batch, now, *, device_id=None, run_id=None):
    full = isinstance(batch, Snapshot)
    with db.transaction() as conn:
        device = authenticate(conn, auth, "writer")
        if full and device.id != device_id:
            raise HTTPException(403, "Invalid writer")
        if not full and batch.task.get("runId") != run_id:
            raise HTTPException(422, "Run ID mismatch")
        if batch.generation < device.generation:
            return {"generation": device.generation}

        updates = prepare(batch.tasks if full else [batch.task], device, now, batch.sentAt)
        previous = {row.id: dict(row._mapping) for row in conn.execute(
            select(runs).where(runs.c.device == device.id))}
        target = {} if full else previous.copy()
        for key, new in updates.items():
            old = previous.get(key)
            if old and new["revision"] == old["revision"]:
                if new["fingerprint"] != old["fingerprint"]:
                    raise HTTPException(409, "Conflicting task revision")
                new = old
            elif old and new["revision"] < old["revision"]:
                new = old
            target[key] = new

        def alive(item):
            return item["expires"] is None or item["expires"] > now

        target = {key: value for key, value in target.items() if alive(value)}
        if batch.generation == device.generation:
            # An ACK may have been lost. Nothing may be added, removed or changed
            # by replaying an already applied generation.
            if target != {key: item for key, item in previous.items() if alive(item)}:
                raise HTTPException(409, "Conflicting generation")
            return {"generation": device.generation}

        _check_quota(conn, device, target)
        removed = previous.keys() - target.keys()
        changed = [key for key, item in target.items() if previous.get(key) != item]
        replace = list(removed | (set(changed) & previous.keys()))
        if replace:
            conn.execute(delete(runs).where(runs.c.device == device.id, runs.c.id.in_(replace)))
        if changed:
            conn.execute(insert(runs), [target[key] for key in changed])
        conn.execute(update(devices).where(devices.c.id == device.id).values(generation=batch.generation))
        return {"generation": batch.generation}


def read_snapshot(db, auth, now):
    with db.transaction(write=False) as conn:
        reader = authenticate(conn, auth, "reader")
        payloads = conn.scalars(select(runs.c.payload).select_from(runs.join(devices)).where(
            devices.c.owner == reader.owner, or_(runs.c.expires.is_(None), runs.c.expires > now),
        ).order_by(runs.c.device, runs.c.id))
        tasks = [json.loads(payload) for payload in payloads]
    ids = {(t["deviceId"], t["runId"]) for t in tasks}
    for task in tasks:
        if (task["deviceId"], task.get("parentRunId")) not in ids:
            task.pop("parent", None)
            task.pop("parentRunId", None)
    return encode({"version": 1, "tasks": tasks})
