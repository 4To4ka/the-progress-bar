"""Storage shared by the API and local account administrator."""
from contextlib import contextmanager
import hashlib
import os
import re
import secrets
import threading
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import (
    BigInteger, Column, Float, ForeignKey, Integer, MetaData, String, Table, Text,
    create_engine, delete, event, func, insert, select, update,
)
from sqlalchemy.engine import URL
from sqlalchemy.pool import StaticPool

schema = MetaData()
version = Table("schema_version", schema, Column("version", Integer, primary_key=True))
owners = Table(
    "owners", schema,
    Column("id", String(32), primary_key=True),
    Column("username", String(64), unique=True, nullable=False),
    Column("password_hash", Text, nullable=False),
)
authorizations = Table(
    "authorizations", schema,
    Column("code_hash", String(64), primary_key=True),
    Column("user_hash", String(64), unique=True, nullable=False),
    Column("role", String(8), nullable=False),
    Column("name", String(96), nullable=False),
    Column("expires", Float, index=True, nullable=False),
    Column("owner", ForeignKey(owners.c.id, ondelete="CASCADE")),
)
devices = Table(
    "devices", schema,
    Column("id", String(32), primary_key=True),
    Column("owner", ForeignKey(owners.c.id, ondelete="CASCADE"), index=True, nullable=False),
    Column("token_hash", String(64), unique=True, nullable=False),
    Column("role", String(8), nullable=False),
    Column("name", String(96), nullable=False),
    Column("generation", BigInteger, nullable=False, default=-1),
)
runs = Table(
    "runs", schema,
    Column("device", ForeignKey(devices.c.id, ondelete="CASCADE"), primary_key=True),
    Column("id", String(36), primary_key=True),
    Column("revision", BigInteger, nullable=False),
    Column("fingerprint", String(64), nullable=False),
    Column("payload", Text, nullable=False),
    Column("size", Integer, nullable=False),
    Column("expires", Float, index=True),
)

hasher = PasswordHasher()
_dummy = hasher.hash(secrets.token_urlsafe())


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def database_url():
    if "PBAR_DATABASE_URL" in os.environ:
        return os.environ["PBAR_DATABASE_URL"]
    return URL.create(
        "postgresql+psycopg", username=os.environ.get("POSTGRES_USER", "progress"),
        password=os.environ["POSTGRES_PASSWORD"], host=os.environ.get("POSTGRES_HOST", "db"),
        database=os.environ.get("POSTGRES_DB", "progress"),
    )


class Database:
    def __init__(self, url, mode):
        if mode not in ("personal", "cloud"):
            raise ValueError("PBAR_MODE must be personal or cloud")
        self.mode = mode
        is_sqlite = str(url).startswith("sqlite")
        options = {}
        self._lock = None
        if is_sqlite:
            options.update(connect_args={"check_same_thread": False, "timeout": 10})
            if str(url) in ("sqlite://", "sqlite:///:memory:"):
                options.update(poolclass=StaticPool)
                self._lock = threading.Lock()
        self.engine = create_engine(url, hide_parameters=True, pool_pre_ping=True, **options)
        if is_sqlite:
            @event.listens_for(self.engine, "connect")
            def sqlite_constraints(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")

        with self.transaction() as conn:
            # Serialize the first boot of multiple PostgreSQL workers.
            if conn.dialect.name == "postgresql":
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(756615303)")
            schema.create_all(conn)
            current = conn.scalar(select(version.c.version))
            if current is None:
                conn.execute(insert(version).values(version=1))
            elif current != 1:
                raise RuntimeError("Unsupported database schema version")
            if mode == "personal" and conn.scalar(select(func.count()).select_from(owners)) > 1:
                raise RuntimeError("A personal instance cannot use a multi-owner database")

    @contextmanager
    def transaction(self, *, write=True):
        # A shared SQLite memory connection is only used by tests.
        if self._lock:
            self._lock.acquire()
        try:
            with self.engine.begin() as conn:
                if write and conn.dialect.name == "sqlite":
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                yield conn
        finally:
            if self._lock:
                self._lock.release()

    def add_user(self, username, password):
        if not re.fullmatch(r"[a-zA-Z0-9._@+-]{1,64}", username):
            raise ValueError("Use 1–64 letters, digits or ._@+- for the username")
        if not 12 <= len(password) <= 256:
            raise ValueError("Use a password of 12–256 characters")
        identifier = uuid.uuid4().hex
        password_hash = hasher.hash(password)
        with self.transaction() as conn:
            conn.execute(select(version).with_for_update())
            if self.mode == "personal" and conn.scalar(select(owners.c.id).limit(1)):
                raise ValueError("This personal instance already has an owner")
            if conn.scalar(select(owners.c.id).where(owners.c.username == username.lower())):
                raise ValueError("This username already exists")
            conn.execute(insert(owners).values(
                id=identifier, username=username.lower(), password_hash=password_hash,
            ))
        return identifier

    def authenticate(self, username, password):
        with self.transaction(write=False) as conn:
            row = conn.execute(select(owners).where(owners.c.username == username.lower())).first()
        try:
            hasher.verify(row.password_hash if row else _dummy, password)
        except VerifyMismatchError:
            return None
        return row.id if row else None

    def expire(self, now):
        with self.transaction() as conn:
            conn.execute(delete(authorizations).where(authorizations.c.expires <= now))
            conn.execute(delete(runs).where(runs.c.expires <= now))

    def grants(self, owner):
        with self.transaction(write=False) as conn:
            return conn.execute(select(devices.c.id, devices.c.name, devices.c.role)
                                .where(devices.c.owner == owner).order_by(devices.c.name)).all()

    def revoke(self, owner, device_id):
        with self.transaction() as conn:
            # Cascading delete removes only this device's published runs.
            result = conn.execute(delete(devices).where(
                devices.c.owner == owner, devices.c.id == device_id,
            ))
            return result.rowcount == 1

    def new_code(self, name, role, expires):
        device_code = secrets.token_urlsafe(32)
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        with self.transaction() as conn:
            while True:
                user_code = "".join(secrets.choice(alphabet) for _ in range(8))
                if not conn.scalar(select(authorizations.c.user_hash).where(
                        authorizations.c.user_hash == digest(user_code))):
                    break
            conn.execute(insert(authorizations).values(
                code_hash=digest(device_code), user_hash=digest(user_code),
                name=name, role=role, expires=expires,
            ))
        return device_code, f"{user_code[:4]}-{user_code[4:]}"

    def pending(self, user_code, now, owner=None):
        user_hash = digest(user_code.upper().replace("-", "").strip())
        with self.transaction(write=owner is not None) as conn:
            query = select(authorizations).where(
                authorizations.c.user_hash == user_hash,
                authorizations.c.expires > now, authorizations.c.owner.is_(None),
            )
            row = conn.execute(query.with_for_update() if owner else query).first()
            if row and owner:
                conn.execute(update(authorizations).where(
                    authorizations.c.code_hash == row.code_hash,
                ).values(owner=owner))
            return row

    def redeem(self, device_code, now):
        with self.transaction() as conn:
            row = conn.execute(select(authorizations).where(
                authorizations.c.code_hash == digest(device_code),
                authorizations.c.expires > now,
            ).with_for_update()).first()
            if not row:
                raise ValueError("Invalid or expired device code")
            if row.owner is None:
                return None
            # Code consumption and device registration must succeed together.
            conn.execute(delete(authorizations).where(authorizations.c.code_hash == row.code_hash))
            token = secrets.token_urlsafe(32)
            device_id = uuid.uuid4().hex
            conn.execute(insert(devices).values(
                id=device_id, owner=row.owner, name=row.name, role=row.role, token_hash=digest(token),
            ))
            return {"token": token, "ownerId": row.owner, "deviceId": device_id}
