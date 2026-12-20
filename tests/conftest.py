import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="hotspot-tests-")
os.environ["SECRET_KEY"] = "test-secret-key"
os.environ["FERNET_KEY"] = "kF8k0m2m8mYb1m3iU4W5pE7gq9o0c6y2l1N3h5J7v9A="
os.environ["HOTSPOT_DB_PATH"] = str(Path(_tmp) / "test.db")
os.environ["HOTSPOT_BACKUP_DIR"] = str(Path(_tmp) / "backups")
os.environ["DISABLE_BACKGROUND"] = "1"
os.environ["OPENAI_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from config import Config  # noqa: E402
from tests.fake_router import FakeRouter  # noqa: E402


@pytest.fixture()
def fake():
    router = FakeRouter()
    yield router
    router.stop()


@pytest.fixture()
def app(tmp_path):
    Config.DB_PATH = str(tmp_path / "t.db")
    Config.BACKUP_DIR = str(tmp_path / "backups")
    from app import create_app
    from security import limiter
    from services import mikrotik_service

    limiter.reset()
    mikrotik_service.invalidate()
    return create_app()


class Client:
    """Test client that automatically sends the CSRF token."""

    def __init__(self, app):
        self.c = app.test_client()

    def token(self):
        self.c.get("/login")
        with self.c.session_transaction() as s:
            return s["csrf"]

    def req(self, method, url, **kw):
        headers = kw.pop("headers", {})
        headers["X-CSRF-Token"] = self.token()
        return getattr(self.c, method)(url, headers=headers, **kw)

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, json=None, **kw):
        return self.req("post", url, json=json, **kw)

    def put(self, url, json=None, **kw):
        return self.req("put", url, json=json, **kw)

    def delete(self, url, **kw):
        return self.req("delete", url, **kw)


def make_login(client, username="admin", password="Password123", role=None):
    client.token()
    resp = client.c.post("/login", data={"username": username, "password": password, "confirm": password,
                                          "csrf_token": client.token()})
    assert resp.status_code in (302, 200), resp.status_code
    return resp


@pytest.fixture()
def admin(app):
    c = Client(app)
    make_login(c)  # first run: creates the admin account
    return c


@pytest.fixture()
def configured(admin, fake):
    resp = admin.post("/api/router/test-connection", json={
        "host": "127.0.0.1", "port": fake.port, "username": "api", "password": "secret", "timeout": 3})
    assert resp.status_code == 200, resp.get_json()
    resp = admin.put("/api/settings/router", json={
        "host": "127.0.0.1", "port": fake.port, "username": "api", "password": "secret", "timeout": 3})
    assert resp.status_code == 200, resp.get_json()
    return admin
