"""service_speak/tts.py: which voice speaks, and what happens when one can't."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from services.service_speak import tts


@pytest.fixture(autouse=True)
def audio_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "AUDIO_STORAGE_PATH", str(tmp_path))
    return tmp_path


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


def test_every_attempt_fits_inside_the_heartbeat_window():
    """A slow voice must not look like a stuck consumer, which would restart the container."""
    from services.service_speak.app import HEARTBEAT_STALE_SECONDS

    assert sum(tts.KOKORO_TIMEOUT_SECONDS) + tts.GTTS_TIMEOUT_SECONDS < HEARTBEAT_STALE_SECONDS
