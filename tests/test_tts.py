"""service_speak/tts.py: which voice speaks, and what happens when one can't."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from common import voice_cloud, voice_config
from services.service_speak import tts


@pytest.fixture(autouse=True)
def audio_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "AUDIO_STORAGE_PATH", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def house(monkeypatch):
    """The saved settings, and what the speech recorded about itself."""
    settings = {
        "provider": "alfred",
        "voices": {"alfred": "bm_lewis", "elevenlabs": "abc", "google": "en-GB-Chirp3-HD-Charon"},
        "elevenlabs_model": "eleven_flash_v2_5",
        "monthly_limit": 1000,
        "used_this_month": 0,
    }
    recorded = []
    monkeypatch.setattr(tts, "_load_choice", lambda: (settings, "test-key"))
    monkeypatch.setattr(tts, "_record", lambda **kwargs: recorded.append(kwargs))
    settings["recorded"] = recorded
    return settings


def _voice_service(content=b"RIFFaudio", error=None):
    response = MagicMock(content=content)
    response.raise_for_status.side_effect = error
    return response


def test_built_in_voice_speaks_first(audio_dir):
    with patch.object(tts.requests, "post", return_value=_voice_service()) as post, patch.object(
        tts, "gTTS"
    ) as google:
        filename = tts.generate_tts("Good evening.")

    assert filename.endswith(".wav")
    assert (audio_dir / filename).read_bytes() == b"RIFFaudio"
    assert post.call_args.kwargs["json"] == {"text": "Good evening.", "voice": "bm_lewis"}
    google.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": requests.ConnectionError("refused")},
        {"return_value": _voice_service(error=requests.HTTPError("500"))},
        {"return_value": _voice_service(content=b"")},
    ],
)
def test_backup_voice_takes_over(failure):
    with patch.object(tts.requests, "post", **failure), patch.object(tts, "gTTS") as google:
        filename = tts.generate_tts("Good evening.")

    assert filename.endswith(".mp3")
    google.return_value.save.assert_called_once()


def test_no_voice_works():
    with patch.object(tts.requests, "post", side_effect=requests.ConnectionError), patch.object(
        tts, "gTTS", side_effect=Exception("offline")
    ):
        assert tts.generate_tts("Good evening.") is None


def test_paid_voice_speaks_and_is_counted(audio_dir, house):
    house["provider"] = "elevenlabs"
    with patch.object(voice_cloud, "synthesize", return_value=b"mp3audio") as paid:
        filename = tts.generate_tts("Good evening.")

    assert (audio_dir / filename).read_bytes() == b"mp3audio"
    paid.assert_called_once_with(
        "elevenlabs", "test-key", "Good evening.", "abc", model="eleven_flash_v2_5"
    )
    assert house["recorded"] == [{"characters": 13}]


def test_failed_paid_voice_falls_back_and_says_why(house):
    house["provider"] = "google"
    with patch.object(
        voice_cloud, "synthesize", side_effect=voice_cloud.VoiceError("no")
    ), patch.object(tts.requests, "post", return_value=_voice_service()):
        filename = tts.generate_tts("Good evening.")

    assert filename.endswith(".wav")
    assert house["recorded"] == [{"problem": "no"}]


def test_monthly_limit_stops_paid_speech_before_it_is_sent(house):
    house.update(provider="elevenlabs", used_this_month=990)
    with patch.object(voice_cloud, "synthesize") as paid, patch.object(
        tts.requests, "post", return_value=_voice_service()
    ):
        assert tts.generate_tts("Good evening.").endswith(".wav")

    paid.assert_not_called()
    assert "limit" in house["recorded"][0]["problem"]


def test_basic_voice_is_used_when_chosen(house):
    house["provider"] = "basic"
    with patch.object(tts.requests, "post") as built_in, patch.object(tts, "gTTS"):
        assert tts.generate_tts("Good evening.").endswith(".mp3")
    built_in.assert_not_called()


def test_chosen_built_in_voice_is_used(house):
    house["voices"]["alfred"] = "bf_emma"
    with patch.object(tts.requests, "post", return_value=_voice_service()) as post:
        tts.generate_tts("Good evening.")
    assert post.call_args.kwargs["json"]["voice"] == "bf_emma"


def test_every_attempt_fits_inside_the_heartbeat_window():
    """A slow voice must not look like a stuck consumer, which would restart the container."""
    from services.service_speak.app import HEARTBEAT_STALE_SECONDS

    longest = (
        sum(voice_cloud.SPEAK_TIMEOUT_SECONDS)
        + sum(tts.KOKORO_TIMEOUT_SECONDS)
        + tts.GTTS_TIMEOUT_SECONDS
    )
    assert longest < HEARTBEAT_STALE_SECONDS


class TestWithoutDatabase:
    def test_built_in_voice_still_speaks(self, monkeypatch):
        monkeypatch.undo()
        with patch.object(tts, "db_connection", side_effect=Exception("down")):
            settings, key = tts._load_choice()
        assert settings["provider"] == voice_config.BUILT_IN
        assert settings["voices"] == {"alfred": "bm_lewis"}
        assert key == ""
