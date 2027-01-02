"""/api/voice routes, the stored settings behind them, and the calls to paid providers."""

import base64
import sqlite3
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
import requests

from common import secrets_utils, voice_cloud, voice_config
from tests.test_api_service import _clear_api_cache, _open_reads, api_app, api_client  # noqa: F401

VOICES = [
    {"id": "v1", "name": "Aria", "gender": "female", "accent": "british"},
    {"id": "v2", "name": "Bertie", "gender": "male", "accent": "british"},
]


class Cursor:
    """The `config` table in SQLite, which spells placeholders differently from MySQL."""

    def __init__(self, db):
        self._cursor = db.cursor()

    def execute(self, sql, args=()):
        self._cursor.execute(sql.replace("%s", "?"), tuple(args))

    def __getattr__(self, name):
        return getattr(self._cursor, name)


@pytest.fixture
def db(monkeypatch):
    import routes.voice as voice_routes

    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.execute("CREATE TABLE config (id INTEGER PRIMARY KEY, name TEXT, value TEXT)")

    @contextmanager
    def db_connection():
        fake = MagicMock()
        fake.cursor.side_effect = lambda: Cursor(connection)
        fake.commit.side_effect = connection.commit
        yield fake

    monkeypatch.setattr(voice_routes, "db_connection", db_connection)
    yield connection
    connection.close()


@pytest.fixture
def as_owner(api_app):  # noqa: F811
    from auth.dependencies import CurrentUser, get_current_user_optional

    def sign_in(user_type):
        api_app.dependency_overrides[get_current_user_optional] = lambda: CurrentUser(1, user_type)

    sign_in("technoking")
    yield sign_in
    api_app.dependency_overrides.pop(get_current_user_optional)


def _stored(db, name):
    return [row[0] for row in db.execute("SELECT value FROM config WHERE name = ?", (name,))]


def test_defaults_before_anything_is_saved(db, api_client):  # noqa: F811
    data = api_client.get("/api/voice/config").json()
    assert data["provider"] == "alfred"
    assert data["voices"] == {"alfred": "bm_lewis"}
    assert data["keys_set"] == []
    genders = [v["gender"] for v in data["built_in_voices"]]
    assert genders.count("male") == genders.count("female") == 4


def test_picking_a_built_in_voice_twice_keeps_one_row(db, as_owner, api_client):  # noqa: F811
    for voice in ("bf_emma", "bm_fable"):
        response = api_client.put("/api/voice/config", json={"provider": "alfred", "voice": voice})
        assert response.status_code == 200
    assert response.json()["voices"]["alfred"] == "bm_fable"
    assert len(_stored(db, "voice_settings")) == 1


def test_key_is_checked_encrypted_and_never_returned(db, as_owner, api_client):  # noqa: F811
    with patch.object(voice_cloud, "list_voices", return_value=VOICES) as check:
        response = api_client.put(
            "/api/voice/config", json={"provider": "elevenlabs", "api_key": "my-test-key"}
        )
    check.assert_called_once_with("elevenlabs", "my-test-key")
    assert response.json()["provider"] == "elevenlabs"
    assert response.json()["keys_set"] == ["elevenlabs"]
    assert response.json()["voices"]["elevenlabs"] == "v2"  # the British man
    assert "my-test-key" not in response.text
    assert "my-test-key" not in api_client.get("/api/voice/config").text
    (stored,) = _stored(db, "voice_key_elevenlabs")
    assert stored != "my-test-key"
    assert secrets_utils.decrypt(stored) == "my-test-key"


def test_rejected_key_changes_nothing(db, as_owner, api_client):  # noqa: F811
    with patch.object(
        voice_cloud, "list_voices", side_effect=voice_cloud.VoiceError("didn't accept the key")
    ):
        response = api_client.put(
            "/api/voice/config", json={"provider": "google", "api_key": "wrong"}
        )
    assert response.status_code == 400
    assert "didn't accept" in response.json()["detail"]
    assert db.execute("SELECT COUNT(*) FROM config").fetchone() == (0,)


@pytest.mark.parametrize(
    "body, status",
    [
        ({"provider": "elevenlabs"}, 400),  # no key anywhere
        ({"provider": "alfred", "voice": "nobody"}, 400),
        ({"provider": "elevenlabs", "elevenlabs_model": "nope"}, 400),
        ({"provider": "elevenlabs", "voice": "../../v1/user"}, 422),
        ({"provider": "elevenlabs", "api_key": "two\nlines"}, 422),
        ({"provider": "alfred", "monthly_limit": 0}, 422),
        ({"provider": "someone"}, 422),
    ],
)
def test_bad_settings_are_refused(db, as_owner, api_client, body, status):  # noqa: F811
    assert api_client.put("/api/voice/config", json=body).status_code == status


def test_removing_the_key_in_use_goes_back_to_the_free_voice(
    db, as_owner, api_client  # noqa: F811
):
    with patch.object(voice_cloud, "list_voices", return_value=VOICES):
        api_client.put("/api/voice/config", json={"provider": "elevenlabs", "api_key": "k"})
    data = api_client.delete("/api/voice/elevenlabs/key").json()
    assert (data["provider"], data["keys_set"]) == ("alfred", [])
    assert _stored(db, "voice_key_elevenlabs") == [""]


@pytest.mark.parametrize(
    "method, path",
    [
        ("put", "/api/voice/config"),
        ("delete", "/api/voice/google/key"),
        ("post", "/api/voice/test"),
        ("get", "/api/voice/elevenlabs/voices"),
    ],
)
def test_only_the_owner_manages_the_voice(db, as_owner, api_client, method, path):  # noqa: F811
    as_owner("resident")
    kwargs = {"json": {"provider": "alfred"}} if method == "put" else {}
    assert getattr(api_client, method)(path, **kwargs).status_code == 403


def test_test_button_speaks_one_line(db, as_owner, api_client):  # noqa: F811
    import routes.voice as voice_routes

    producer = MagicMock()
    with patch.object(voice_routes, "get_producer", return_value=producer):
        assert api_client.post("/api/voice/test").status_code == 200
    topic, message = producer.send.call_args.args
    assert topic == "speak"
    assert message["skip_personality"] and message["bypass_sleeping_gate"]


def test_usage_starts_again_each_month(db):
    cursor = Cursor(db)
    with patch.object(voice_config, "this_month", return_value="2027-01"):
        voice_config.add_usage(cursor, 40)
        voice_config.add_usage(cursor, 2)
        assert voice_config.load(cursor)["used_this_month"] == 42
    with patch.object(voice_config, "this_month", return_value="2027-02"):
        assert voice_config.load(cursor)["used_this_month"] == 0


def test_damaged_settings_fall_back_to_the_free_voice(db):
    cursor = Cursor(db)
    db.execute("INSERT INTO config (name, value) VALUES ('voice_settings', '{broken')")
    assert voice_config.load(cursor)["provider"] == "alfred"


def _answer(status=200, json=None, content=b"", text=""):
    response = MagicMock(status_code=status, ok=status < 400, content=content, text=text)
    response.json.return_value = json
    return response


class TestProviders:
    def test_elevenlabs_voices_cover_every_page_british_first(self):
        pages = [
            _answer(
                json={
                    "voices": [{"voice_id": "a", "name": "Al", "labels": {"accent": "american"}}],
                    "has_more": True,
                    "next_page_token": "t",
                }
            ),
            _answer(
                json={
                    "voices": [
                        {
                            "voice_id": "b",
                            "name": "Bo",
                            "labels": {"accent": "British", "gender": "male"},
                        }
                    ],
                    "has_more": False,
                }
            ),
        ]
        with patch.object(voice_cloud.requests, "request", side_effect=pages) as request:
            voices = voice_cloud.list_voices("elevenlabs", "key")
        assert [v["id"] for v in voices] == ["b", "a"]
        assert voice_cloud.default_voice(voices) == "b"
        assert request.call_args.kwargs["params"]["next_page_token"] == "t"

    def test_google_offers_only_its_natural_voices(self):
        answer = _answer(
            json={
                "voices": [
                    {"name": "en-GB-Standard-A", "ssmlGender": "FEMALE"},
                    {"name": "en-GB-Chirp3-HD-Charon", "ssmlGender": "MALE"},
                ]
            }
        )
        with patch.object(voice_cloud.requests, "request", return_value=answer):
            (voice,) = voice_cloud.list_voices("google", "key")
        assert (voice["name"], voice["gender"]) == ("Charon", "male")

    def test_google_speech_is_decoded(self):
        answer = _answer(json={"audioContent": base64.b64encode(b"mp3").decode()})
        with patch.object(voice_cloud.requests, "request", return_value=answer) as request:
            assert voice_cloud.synthesize("google", "secret-key", "Hi", "v") == b"mp3"
        assert "secret-key" not in str(request.call_args.args)

    @pytest.mark.parametrize(
        "provider, status, text, expected",
        [
            ("elevenlabs", 401, '{"detail":{"status":"quota_exceeded"}}', "no characters left"),
            ("elevenlabs", 401, '{"detail":{"status":"invalid_api_key"}}', "didn't accept"),
            ("elevenlabs", 401, '{"detail":{"status":"missing_permissions"}}', "permission"),
            ("elevenlabs", 404, "", "no longer has"),
            ("google", 400, '{"reason": "API_KEY_INVALID"}', "didn't accept"),
            ("google", 403, '{"reason": "SERVICE_DISABLED"}', "Turn on"),
            ("google", 500, "", "error (500)"),
        ],
    )
    def test_refusals_are_explained(self, provider, status, text, expected):
        with patch.object(
            voice_cloud.requests, "request", return_value=_answer(status, text=text)
        ), pytest.raises(voice_cloud.VoiceError) as refused:
            voice_cloud.synthesize(provider, "secret-key", "Hi", "v")
        assert expected in str(refused.value)
        assert "secret-key" not in str(refused.value)

    def test_unreachable_provider(self):
        with patch.object(
            voice_cloud.requests, "request", side_effect=requests.ConnectionError
        ), pytest.raises(voice_cloud.VoiceError, match="can't be reached"):
            voice_cloud.list_voices("google", "key")
