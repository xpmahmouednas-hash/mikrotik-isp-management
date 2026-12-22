import json

import pytest

from mikrotik_agent import collect_snapshot, load_settings, normalize_rows, sync_once
from tests.conftest import Client, make_login


class FakeAgentRouter:
    def __init__(self, *_args, **_kwargs):
        self.connected = False
        self.closed = False
        self.commands = []

    def connect(self):
        self.connected = True

    def login(self, username, password):
        assert username == "router-user"
        assert password == "router-password"

    def talk(self, command):
        self.commands.append(command)
        replies = {
            "/system/resource/print": {"data": [{"version": "7.16"}]},
            "/ip/hotspot/active/print": {"rows": [{"user": "alice"}]},
            "/ip/hotspot/user/profile/print": [{"name": "default"}],
        }
        return replies[command]

    def close(self):
        self.closed = True


def test_agent_settings_require_sync_token(monkeypatch):
    monkeypatch.delenv("SYNC_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="SYNC_TOKEN is required"):
        load_settings()


def test_normalize_rows_accepts_lists_and_wrapped_dicts():
    assert normalize_rows([{"name": "one"}]) == [{"name": "one"}]
    assert normalize_rows({"rows": [{"name": "two"}]}) == [{"name": "two"}]
    assert normalize_rows({"data": {"name": "three"}}) == [{"name": "three"}]
    assert normalize_rows({"name": "four"}) == [{"name": "four"}]
    assert normalize_rows(None) == []


def test_agent_collects_and_posts_snapshot_and_closes_router(monkeypatch):
    monkeypatch.setenv("SYNC_TOKEN", "test-token")
    monkeypatch.setenv("MIKROTIK_USER", "router-user")
    monkeypatch.setenv("MIKROTIK_PASS", "router-password")
    settings = load_settings()
    router = FakeAgentRouter()
    posted = {}

    class Response:
        def raise_for_status(self):
            return None

    def post(url, **kwargs):
        posted.update(url=url, **kwargs)
        return Response()

    snapshot = sync_once(
        settings,
        api_factory=lambda *_args, **_kwargs: router,
        post=post,
    )

    assert snapshot == {
        "resources": {"version": "7.16"},
        "active_users": [{"user": "alice"}],
        "profiles": [{"name": "default"}],
    }
    assert posted["url"] == settings.cloud_sync_url
    assert posted["headers"] == {"Authorization": "Bearer test-token"}
    assert posted["timeout"] == 15
    assert router.closed is True
    assert router.commands == [
        "/system/resource/print",
        "/ip/hotspot/active/print",
        "/ip/hotspot/user/profile/print",
    ]


def test_agent_closes_router_when_cloud_post_fails(monkeypatch):
    monkeypatch.setenv("SYNC_TOKEN", "test-token")
    monkeypatch.setenv("MIKROTIK_USER", "router-user")
    monkeypatch.setenv("MIKROTIK_PASS", "router-password")
    settings = load_settings()
    router = FakeAgentRouter()

    def failing_post(*_args, **_kwargs):
        raise OSError("cloud unavailable")

    with pytest.raises(OSError, match="cloud unavailable"):
        sync_once(settings, api_factory=lambda *_args, **_kwargs: router, post=failing_post)
    assert router.closed is True


def test_sync_endpoint_auth_validation_and_snapshot_write(app, monkeypatch, tmp_path):
    database_path = tmp_path / "data" / "app.sqlite"
    snapshot_path = database_path.parent / "mikrotik_snapshot.json"
    monkeypatch.setenv("SQLITE_PATH", str(database_path))
    monkeypatch.setenv("SYNC_TOKEN", "correct-token")
    client = app.test_client()
    payload = {
        "resources": {"version": "7.16"},
        "active_users": [{"user": "alice"}],
        "profiles": [{"name": "default"}],
    }

    assert client.post("/api/sync/mikrotik", json=payload).status_code == 401
    assert client.post(
        "/api/sync/mikrotik",
        json=payload,
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 401

    response = client.post(
        "/api/sync/mikrotik",
        json=payload,
        headers={"X-Sync-Token": "correct-token"},
    )
    assert response.status_code == 200
    saved = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert saved["resources"] == payload["resources"]
    assert saved["active_users"] == payload["active_users"]
    assert saved["profiles"] == payload["profiles"]
    assert saved["last_synced_at"].endswith("Z")
    assert list(snapshot_path.parent.glob("*.tmp")) == []

    bearer_response = client.post(
        "/api/sync/mikrotik",
        json=payload,
        headers={"Authorization": "Bearer correct-token"},
    )
    assert bearer_response.status_code == 200


def test_sync_endpoint_rejects_bad_json_and_missing_configuration(app, monkeypatch):
    client = app.test_client()
    monkeypatch.setenv("SYNC_TOKEN", "correct-token")

    response = client.post(
        "/api/sync/mikrotik",
        data="[]",
        content_type="application/json",
        headers={"X-Sync-Token": "correct-token"},
    )
    assert response.status_code == 400

    monkeypatch.delenv("SYNC_TOKEN")
    response = client.post("/api/sync/mikrotik", json={})
    assert response.status_code == 503


def test_sync_status_requires_login_and_reports_snapshot_counts(app, monkeypatch, tmp_path):
    database_path = tmp_path / "data" / "app.sqlite"
    snapshot_path = database_path.parent / "mikrotik_snapshot.json"
    monkeypatch.setenv("SQLITE_PATH", str(database_path))
    snapshot_path.parent.mkdir(parents=True)
    snapshot_path.write_text(json.dumps({
        "last_synced_at": "2026-12-22T00:00:00Z",
        "resources": {"version": "7.16"},
        "active_users": [{"user": "alice"}, {"user": "bob"}],
        "profiles": [{"name": "default"}],
    }), encoding="utf-8")

    client = app.test_client()
    assert client.get("/api/sync/mikrotik/status").status_code == 401
    authenticated = Client(app)
    make_login(authenticated)
    response = authenticated.get("/api/sync/mikrotik/status")
    assert response.status_code == 200
    assert response.get_json()["data"] == {
        "last_synced_at": "2026-12-22T00:00:00Z",
        "active_users_count": 2,
        "profiles_count": 1,
        "resources": {"version": "7.16"},
    }
