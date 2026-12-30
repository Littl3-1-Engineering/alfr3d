"""Who may read: the sign-in gate in front of every GET, the /ws handshake, and what a new
install is seeded with."""

import hashlib
import os
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "service_api"))
os.environ.setdefault("MYSQL_DATABASE", "localhost")
os.environ.setdefault("MYSQL_USER", "root")
os.environ.setdefault("MYSQL_PSWD", "testrootpassword")
os.environ.setdefault("MYSQL_NAME", "test_alfr3d_db")
os.environ.setdefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092")
os.environ.setdefault("ALFR3D_ENV_NAME", "test")
os.environ.setdefault(
    "ALFR3D_SECRETS_KEY",
    "8pS1sOe6r8kM2v3z1Q5X0jz3n5aQ6l1V9j0k3m0zQeM=",  # pragma: allowlist secret
)

from auth import jwt_utils, read_gate, seed_check  # noqa: E402

PRIVATE = (
    "/api/calendar/events",
    "/api/users",
    "/api/users-with-devices",
    "/api/situational-awareness",
    "/api/events",
    "/api/events/stream",
    "/api/stream/cameras",
    "/api/stream/camera/1/snapshot",
    "/api/stream/hls/1/index.m3u8",
    "/api/stream/hls/1/seg_00001.ts",
    "/api/system/config",
    "/api/context/snapshot",
    "/api/project-tree",
)


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("ALFR3D_OPEN_READS", raising=False)
    from app import app

    return TestClient(app)


def _token(ttl=15):
    return jwt_utils.create_access_token(7, "guest", ttl_minutes=ttl)


def _bearer(ttl=15):
    return {"Authorization": f"Bearer {_token(ttl)}"}


@pytest.mark.parametrize("path", PRIVATE)
def test_private_reads_need_a_token(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers=_bearer(ttl=-1)).status_code == 401
    assert client.get(path, headers={"Authorization": "Basic abc"}).status_code == 401


def test_every_get_route_is_private_unless_listed(client):
    """The public surface, spelled out: a new open route has to be added here on purpose."""
    paths = [p for p, ops in client.app.openapi()["paths"].items() if "get" in ops]
    assert len(paths) > 50
    public = {p for p in paths if p.startswith("/api/") and read_gate._is_public(p)}
    assert public == {
        "/api/auth/setup-status",
        "/api/tls/ca",
        "/api/tls/ca.crt",
        "/api/health",
        "/api/kanji/today",
        "/api/music/spotify/callback",
        "/api/audio/{filename}",
    }
    assert all(p.startswith("/api/") for p in paths)


def test_signed_in_user_of_any_role_can_read(client):
    assert client.get("/api/events", headers=_bearer()).status_code == 200


def test_open_reads_setting_restores_anonymous_reads(client, monkeypatch):
    monkeypatch.setenv("ALFR3D_OPEN_READS", "true")
    assert client.get("/api/events").status_code == 200


def test_old_deck_connection_probe_gets_an_empty_list(client):
    response = client.get("/api/devices")
    assert (response.status_code, response.json()) == (200, [])
    # a stale token must still say so, or the Deck would never refresh it
    assert client.get("/api/devices", headers=_bearer(ttl=-1)).status_code == 401


def test_writes_are_not_affected(client):
    assert client.post("/api/users", json={}).status_code in (401, 422)


def test_ws_refuses_anonymous_and_expired(client):
    for protocols in (None, ["alfr3d.bearer"], ["alfr3d.bearer", _token(ttl=-1)]):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", subprotocols=protocols):
                pass


def test_ws_accepts_token_as_subprotocol_or_header(client):
    with client.websocket_connect("/ws", subprotocols=["alfr3d.bearer", _token()]) as ws:
        assert ws.accepted_subprotocol == "alfr3d.bearer"
    with client.websocket_connect("/ws", headers=_bearer()):
        pass


def test_ws_open_reads_accepts_anonymous(client, monkeypatch):
    monkeypatch.setenv("ALFR3D_OPEN_READS", "true")
    with client.websocket_connect("/ws"):
        pass


# --- what a new install starts with ----------------------------------------------------------


def test_no_account_or_password_is_seeded():
    for sql in (ROOT / "setup").glob("*.sql"):
        assert not re.search(r"pbkdf2:|scrypt:", sql.read_text()), sql.name
    schema = (ROOT / "setup" / "createTables.sql").read_text()
    users = re.findall(
        r"INSERT INTO `user` .*VALUES \('\d+', '([^']+)', '([^']*)', '([^']*)'", schema
    )
    assert users == [("unknown", "", "")]


def test_seeded_password_is_reported(caplog):
    def db(rows):
        connection = MagicMock()
        connection.return_value.__enter__.return_value.cursor.return_value.fetchall.return_value = (
            rows
        )
        return connection

    assert seed_check.warn_if_seeded_password(db([("someone", "pbkdf2:sha256:1$x$y")])) == []
    fingerprint = hashlib.sha256(b"published").hexdigest()
    with patch.object(seed_check, "_SEEDED_HASH_FINGERPRINT", fingerprint):
        assert seed_check.warn_if_seeded_password(db([("someone", "published")])) == ["someone"]
    assert "SECURITY" in caplog.text


def test_infrastructure_ports_default_to_localhost():
    compose = (ROOT / "docker-compose.yml").read_text()
    published = re.findall(r'^\s+- "(\S+:(?:\d+|\$\{ZOOKEEPER_CLIENT_PORT\}))"$', compose, re.M)
    assert len(published) == 10
    open_to_lan = [p for p in published if not p.startswith("${INFRA_BIND_ADDRESS:-127.0.0.1}:")]
    assert sorted(open_to_lan) == ["443:443", "5001:5001", "8000:8000", "80:80"]
