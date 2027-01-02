"""Voice engine for ALFR3D: turns a sentence into speech on this machine, with no cloud service.

A thin HTTP wrapper around the Kokoro-82M model (Apache 2.0). It is its own container so the
model's memory and its phonemizer dependency (GPL-3.0) stay apart from the other services, which
only ever talk to it over HTTP. Reached by service-speak on the compose network; no port is
published.

    GET  /health            -> 200 once the model is loaded
    POST /speech            {"text": "...", "voice": "bm_lewis"} -> audio/wav
"""

import io
import json
import logging
import os
import sys
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

logger = logging.getLogger("VoiceService")
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
logger.addHandler(_handler)

PORT = int(os.environ.get("VOICE_PORT", "5004"))
MODEL_PATH = os.environ.get("KOKORO_MODEL_PATH", "/models/kokoro.onnx")
VOICES_PATH = os.environ.get("KOKORO_VOICES_PATH", "/models/voices.bin")
DEFAULT_VOICE = "bm_lewis"
MAX_TEXT_CHARS = 2000
MAX_BODY_BYTES = 16 * 1024


class RequestError(ValueError):
    """The caller sent something that can't be spoken; its message goes back to them."""


class Synthesizer:
    """Loads the model once and speaks one sentence at a time.

    The lock keeps two requests from splitting the processor between them, which would make both
    slower than taking turns.
    """

    def __init__(self, engine):
        self._engine = engine
        self._voices = set(engine.get_voices())
        self._lock = threading.Lock()

    def speak(self, text, voice):
        if voice not in self._voices:
            raise RequestError("unknown voice")
        # Kokoro names voices by accent first: "b" voices are British, the rest speak American.
        lang = "en-gb" if voice.startswith("b") else "en-us"
        with self._lock:
            samples, rate = self._engine.create(text, voice=voice, lang=lang)
        return to_wav(samples, rate)


def to_wav(samples, rate):
    """Mono float samples in [-1, 1] as a 16-bit WAV file."""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm.tobytes())
    return buffer.getvalue()


def parse_request(body):
    """(text, voice) from a JSON body, or RequestError."""
    try:
        data = json.loads(body)
    except ValueError:
        raise RequestError("body must be JSON") from None
    if not isinstance(data, dict):
        raise RequestError("body must be a JSON object")
    text, voice = data.get("text"), data.get("voice") or DEFAULT_VOICE
    if not isinstance(text, str) or not text.strip():
        raise RequestError("text is required")
    if len(text) > MAX_TEXT_CHARS:
        raise RequestError(f"text is longer than {MAX_TEXT_CHARS} characters")
    if not isinstance(voice, str):
        raise RequestError("voice must be a string")
    return text.strip(), voice


def make_handler(synthesizer):
    class Handler(BaseHTTPRequestHandler):
        def _reply(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _reply_json(self, status, payload):
            self._reply(status, json.dumps(payload).encode())

        def do_GET(self):
            if self.path == "/health":
                self._reply_json(200, {"status": "ok"})
            else:
                self._reply_json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/speech":
                self._reply_json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= MAX_BODY_BYTES:
                    raise RequestError("body is empty or too large")
                audio = synthesizer.speak(*parse_request(self.rfile.read(length)))
            except RequestError as e:
                self._reply_json(400, {"error": str(e)})
            except Exception:
                logger.exception("Speech failed")
                self._reply_json(500, {"error": "speech failed"})
            else:
                self._reply(200, audio, "audio/wav")

        def log_message(self, format, *args):
            logger.debug(format, *args)

    return Handler


def main():
    from kokoro_onnx import Kokoro

    logger.info("Loading the voice model")
    synthesizer = Synthesizer(Kokoro(MODEL_PATH, VOICES_PATH))
    # The first sentence after a start is slower; spend that here, before reporting healthy.
    synthesizer.speak("Ready.", DEFAULT_VOICE)
    logger.info(f"Voice engine listening on port {PORT}")
    ThreadingHTTPServer(("", PORT), make_handler(synthesizer)).serve_forever()


if __name__ == "__main__":
    main()
