"""Shared fixtures. Tests run on SQLite; production targets PostgreSQL.

Set STEPBOUND_TEST_DATABASE_URL to a Postgres URL to run the same suite against Postgres.
"""
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "Q2xhdWRlU3RlcEJvdW5kVGVzdEtleTAxMjM0NTY3ODk=")
os.environ.setdefault("ENABLE_MOCK_PROVIDER", "true")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401  (register tables)
from app.db import Base, get_db

TEST_URL = os.environ.get("STEPBOUND_TEST_DATABASE_URL", "sqlite+pysqlite:///./test.db")


@pytest.fixture()
def engine():
    eng = create_engine(TEST_URL)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def db(engine):
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    yield session
    session.close()


@pytest.fixture()
def client(engine):
    from app.main import create_app

    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app = create_app()
    app.dependency_overrides[get_db] = _get_db
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def logged_in(client):
    """A client with a dev-login session for test@example.com."""
    r = client.post("/api/auth/dev-login", json={"email": "test@example.com"})
    assert r.status_code == 200, r.text
    return client
