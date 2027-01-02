"""service_voice/server.py with a stand-in for the speech model."""

import io
import json
import threading
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer

import pytest

np = pytest.importorskip("numpy")

from services.service_voice import server  # noqa: E402


class FakeModel:
    def __init__(self):
        self.calls = []

    def get_voices(self):
        return ["bm_lewis", "af_heart"]

    def create(self, text, voice, lang):
        self.calls.append((text, voice, lang))
        return np.array([0.0, 0.5, -2.0], dtype=np.float32), 24000


@pytest.fixture
def voice():
    model = FakeModel()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(server.Synthesizer(model)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield model, f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


def _post(base, body):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return urllib.request.urlopen(urllib.request.Request(f"{base}/speech", data=data), timeout=5)


def test_speech_is_a_playable_wav(voice):
    model, base = voice
    with _post(base, {"text": " Hello. "}) as response:
        assert response.headers["Content-Type"] == "audio/wav"
        with wave.open(io.BytesIO(response.read())) as audio:
            assert (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) == (
                24000,
                1,
                2,
            )
            frames = np.frombuffer(audio.readframes(3), dtype="<i2")
    assert frames.tolist() == [0, 16383, -32767]  # out-of-range samples are clipped, not wrapped
    assert model.calls == [("Hello.", "bm_lewis", "en-gb")]


def test_american_voices_get_american_pronunciation(voice):
    model, base = voice
    _post(base, {"text": "Hello.", "voice": "af_heart"}).close()
    assert model.calls[0][2] == "en-us"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        {"text": "  "},
        {"text": "x" * 2001},
        {"text": "Hi", "voice": "nobody"},
        {"text": "Hi", "voice": 3},
    ],
)
def test_bad_requests_are_refused(voice, body):
    model, base = voice
    with pytest.raises(urllib.error.HTTPError) as refused:
        _post(base, body)
    assert refused.value.code == 400
    assert model.calls == []


def test_health(voice):
    with urllib.request.urlopen(f"{voice[1]}/health", timeout=5) as response:
        assert response.status == 200
