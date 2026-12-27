"""Use disposable data only. Optionally run the same suite against PostgreSQL."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import URL


@pytest.fixture(scope="session")
def postgres(tmp_path_factory):
    binary_dir = os.getenv("PBAR_TEST_POSTGRES_BIN")
    if not binary_dir:
        yield None
        return
    directory = tmp_path_factory.mktemp("postgres")
    cluster = directory / "data"
    password = secrets.token_urlsafe(24)
    password_file = directory / "initial-password"
    password_file.write_text(password, encoding="ascii")
    binaries = Path(binary_dir).resolve(strict=True)
    suffix = ".exe" if os.name == "nt" else ""
    ctl = [str(binaries / ("pg_ctl" + suffix)), "-D", str(cluster), "-w", "-t", "20"]
    try:
        subprocess.run([str(binaries / ("initdb" + suffix)), "-D", str(cluster),
                        "-U", "test_runner", "--pwfile", str(password_file),
                        "-A", "scram-sha-256", "-E", "UTF8", "--locale=C"], check=True)
    finally:
        password_file.unlink()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    subprocess.run(ctl + ["-l", str(directory / "postgres.log"), "-o",
                          f"-h 127.0.0.1 -p {port}", "start"], check=True)
    try:
        yield URL.create("postgresql+psycopg", username="test_runner", password=password,
                         host="127.0.0.1", port=port, database="postgres")
    finally:
        subprocess.run(ctl + ["-m", "fast", "stop"], check=True)


@pytest.fixture
def url(postgres, tmp_path):
    if postgres is None:
        return f"sqlite:///{tmp_path / 'progress.db'}"
    engine = create_engine(postgres, isolation_level="AUTOCOMMIT")
    name = "db_" + uuid.uuid4().hex
    with engine.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {name}")
    engine.dispose()
    return postgres.set(database=name)
