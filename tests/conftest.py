import os

os.environ["CARGO_DATABASE_URL"] = "sqlite://"
os.environ["CARGO_SECRET_KEY"] = "test-secret"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from cargo.db import Base, SessionLocal, engine  # noqa: E402
from cargo.main import app  # noqa: E402
from cargo.models import Hub  # noqa: E402
from cargo.seed import seed  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        seed(session, with_shipments=False)
        yield session


@pytest.fixture()
def hub(db):
    codes = {h.code: h.id for h in db.scalars(select(Hub))}
    return codes.__getitem__


@pytest.fixture()
def client(db):
    with TestClient(app) as c:
        yield c


def login(client, username, password):
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def agent(client):
    return login(client, "agent", "agent123")


@pytest.fixture()
def shipper(client):
    return login(client, "acme", "shipper123")


@pytest.fixture()
def wh(client):
    return login(client, "warehouse", "warehouse123")


@pytest.fixture()
def admin(client):
    return login(client, "admin", "admin123")
