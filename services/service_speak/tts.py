"""Turns a line of text into an audio file, trying each voice in order until one works.

The built-in voice (Kokoro, in the service-voice container) runs on this machine. gTTS, the
Google Translate voice, is only the backup for when that container is down: it sounds worse and
sends the text to Google.
"""

import logging
import os
import secrets
from datetime import datetime

import requests
from gtts import gTTS

logger = logging.getLogger("SpeakService")

AUDIO_STORAGE_PATH = os.environ.get("AUDIO_STORAGE_PATH", "/tmp/audio")
VOICE_SERVICE_URL = os.environ.get("VOICE_SERVICE_URL", "http://service-voice:5004")
DEFAULT_KOKORO_VOICE = "bm_lewis"

# (connect, read). Connecting is quick or hopeless; speaking a long line on a small machine is not.
# Every attempt for one line has to fit inside HEARTBEAT_STALE_SECONDS in app.py.
KOKORO_TIMEOUT_SECONDS = (3, 40)
GTTS_TIMEOUT_SECONDS = 20


def _new_path(extension):
    timestamp = datetime.now().strftime("%Y%m%d%H%M%S%f")
    filename = f"speech_{timestamp}_{secrets.token_hex(8)}.{extension}"
    return filename, os.path.join(AUDIO_STORAGE_PATH, filename)


def _save(audio, extension):
    """Write finished audio to the shared folder and return its filename."""
    if not audio:
        raise ValueError("the voice returned no audio")
    filename, path = _new_path(extension)
    with open(path, "wb") as f:
        f.write(audio)
    return filename


def speak_kokoro(text, voice=None):
    response = requests.post(
        f"{VOICE_SERVICE_URL}/speech",
        json={"text": text, "voice": voice or DEFAULT_KOKORO_VOICE},
        timeout=KOKORO_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return _save(response.content, "wav")


def speak_gtts(text):
    filename, path = _new_path("mp3")
    gTTS(text=text, lang="en", tld="co.uk", slow=False, timeout=GTTS_TIMEOUT_SECONDS).save(path)
    return filename


def generate_tts(text):
    """Speak `text` into a file in AUDIO_STORAGE_PATH. Returns its filename, or None if no voice
    worked."""
    for name, speak in (("built-in", speak_kokoro), ("Google Translate", speak_gtts)):
        try:
            filename = speak(text)
        except Exception as e:
            logger.warning(f"The {name} voice failed: {e}")
            continue
        logger.info(f"Spoke with the {name} voice: {filename}")
        return filename
    return None
