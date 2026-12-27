"""ASGI factory. Run with uvicorn server.app:create_app --factory."""
import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager, suppress
import logging
import os
from pathlib import Path
import threading
import time
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from . import database
from .snapshots import MAX_BODY, Single, Snapshot, disconnect, publish, read_snapshot

CODE_LIFETIME = 600
POLL_INTERVAL = 3
template = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=True,
).get_template("connect.html")


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=96)
    role: Literal["writer", "reader"]


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deviceCode: str = Field(min_length=1, max_length=128)


class LimitBody:
    """Bound even chunked uploads before the JSON parser starts buffering."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("PUT", "POST"):
            maximum = MAX_BODY if scope["method"] == "PUT" else 8192
            data = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                data.extend(message.get("body", b""))
                if len(data) > maximum:
                    return await Response(status_code=413)(scope, receive, send)
                if not message.get("more_body"):
                    break

            async def body():
                return {"type": "http.request", "body": bytes(data), "more_body": False}

            await self.app(scope, body, send)
        else:
            await self.app(scope, receive, send)


class Throttle:
    """Per-worker bounds for unauthenticated requests. Also rate limit at the edge."""
    def __init__(self):
        self.buckets = OrderedDict()
        self.lock = threading.Lock()

    def check(self, request, limit):
        key = (request.client.host if request.client else "", request.url.path)
        now = time.monotonic()
        with self.lock:
            start, count = self.buckets.get(key, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            if count >= limit:
                raise HTTPException(429, "Try again later", headers={"Retry-After": "60"})
            self.buckets[key] = (start, count + 1)
            self.buckets.move_to_end(key)
            if len(self.buckets) > 8192:
                self.buckets.popitem(last=False)


async def form_data(request, origin):
    if request.headers.get("origin", origin) != origin:
        raise HTTPException(403, "Invalid form origin")
    if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Expected URL encoded form")
    try:
        data = parse_qs((await request.body()).decode(), max_num_fields=8, errors="strict")
        if any(len(values) != 1 or "\x00" in values[0] for values in data.values()):
            raise ValueError
        return {key: values[0] for key, values in data.items()}
    except ValueError as error:
        raise HTTPException(400, "Invalid form") from error


def create_app(*, database_url=None, public_url=None, mode=None, clock=time.time):
    origin = (public_url or os.environ.get("PBAR_PUBLIC_URL", "http://127.0.0.1:8000")).rstrip("/")
    url = urlsplit(origin)
    local = url.hostname in ("localhost", "127.0.0.1", "::1")
    if (not url.hostname or url.username is not None or url.query or url.fragment or url.path
            or not (url.scheme == "https" or local and url.scheme == "http")):
        raise ValueError("PBAR_PUBLIC_URL must be an HTTPS origin or an HTTP loopback origin")
    db = database.Database(database_url or database.database_url(), mode or os.getenv("PBAR_MODE", "personal"))
    throttle = Throttle()
    password_slots = asyncio.Semaphore(3)

    async def sweep():
        while True:
            await asyncio.sleep(30)
            try:
                await run_in_threadpool(db.expire, clock())
            except SQLAlchemyError:
                logging.getLogger(__name__).warning("Cleanup failed, will retry in 30 seconds")

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(db.expire, clock())
        cleanup = asyncio.create_task(sweep())
        try:
            yield
        finally:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup
            db.engine.dispose()

    app = FastAPI(title="The Progress Bar", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.db = db

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
            "form-action 'self'; base-uri 'none'"
        )
        return response

    app.add_middleware(LimitBody)

    @app.exception_handler(RequestValidationError)
    async def invalid(_, __):
        # Do not echo raw snapshots or credentials in validation messages.
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    @app.get("/health")
    def health():
        with db.transaction(write=False) as conn:
            conn.exec_driver_sql("SELECT 1")
        return {"status": "ok"}

    @app.post("/v1/device/code")
    def new_code(body: CodeRequest, request: Request):
        throttle.check(request, 24)
        if not body.name.isprintable():
            raise HTTPException(422, "Invalid device name")
        secret, code = db.new_code(body.name, body.role, clock() + CODE_LIFETIME)
        return {"deviceCode": secret, "userCode": code, "expiresIn": CODE_LIFETIME,
                "verificationUri": origin + "/activate", "interval": POLL_INTERVAL}

    @app.post("/v1/device/token")
    def get_token(body: TokenRequest, request: Request):
        throttle.check(request, 180)
        try:
            grant = db.redeem(body.deviceCode, clock())
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return grant if grant else JSONResponse({"status": "pending"}, status_code=202)

    @app.delete("/v1/device", status_code=204)
    def logout(authorization: str = Header("")):
        disconnect(db, authorization)
        return Response(status_code=204)

    @app.get("/activate", response_class=HTMLResponse)
    def activate():
        return template.render(page="code")

    @app.get("/devices", response_class=HTMLResponse)
    def devices():
        return template.render(page="devices")

    async def account(form):
        async with password_slots:
            return await run_in_threadpool(db.authenticate, form.get("username", ""), form.get("password", ""))

    @app.post("/activate", response_class=HTMLResponse)
    async def approve(request: Request):
        throttle.check(request, 18)
        form = await form_data(request, origin)
        code = form.get("code", "")
        owner = None
        if form.get("approve") == "yes":
            owner = await account(form)
            if not owner:
                return HTMLResponse(template.render(page="code", error="Проверьте логин и пароль."), 401)
        device = await run_in_threadpool(db.pending, code, clock(), owner)
        if not device:
            return HTMLResponse(template.render(page="code", error="Проверьте код или запросите новый."), 400)
        return template.render(page="done" if owner else "confirm", device=device, code=code)

    @app.post("/devices", response_class=HTMLResponse)
    async def manage(request: Request):
        throttle.check(request, 12)
        form = await form_data(request, origin)
        owner = await account(form)
        if not owner:
            return HTMLResponse(template.render(page="devices", error="Проверьте логин и пароль."), 401)
        if device_id := form.get("revoke"):
            if not await run_in_threadpool(db.revoke, owner, device_id):
                raise HTTPException(404, "Device not found")
        return template.render(page="devices", grants=await run_in_threadpool(db.grants, owner),
                               username=form.get("username"), revoked=bool(device_id))

    @app.put("/v1/runs/{run_id}")
    def put_run(run_id: str, body: Single, authorization: str = Header("")):
        return publish(db, authorization, body, clock(), run_id=run_id)

    @app.put("/v1/devices/{device_id}/snapshot")
    def put_snapshot(device_id: str, body: Snapshot, authorization: str = Header("")):
        return publish(db, authorization, body, clock(), device_id=device_id)

    @app.get("/v1/snapshot")
    def get_snapshot(authorization: str = Header(""), if_none_match: str = Header("")):
        data = read_snapshot(db, authorization, clock())
        etag = '"' + database.digest(data) + '"'
        headers = {"ETag": etag, "Vary": "Authorization", "Cache-Control": "private, no-store"}
        if any(tag.strip().removeprefix("W/") in ("*", etag) for tag in if_none_match.split(",")):
            return Response(status_code=304, headers=headers)
        return Response(data, media_type="application/json", headers=headers)

    return app
