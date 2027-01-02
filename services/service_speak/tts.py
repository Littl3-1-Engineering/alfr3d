"""Turns a line of text into an audio file, trying each voice in order until one works.

The household picks the first voice (common/voice_config.py). A paid voice that fails or has
reached the monthly limit gives way to the built-in one (Kokoro, in the service-voice container),
which runs on this machine. gTTS, the Google Translate voice, is the backup for when that container
is down: it sounds worse and sends the text to Google.
"""

import logging
import os
import secrets
import sys
from datetime import datetime

import requests
from gtts import gTTS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../common"))
from common import db_connection, voice_cloud, voice_config  # noqa: E402

logger = logging.getLogger("SpeakService")

AUDIO_STORAGE_PATH = os.environ.get("AUDIO_STORAGE_PATH", "/tmp/audio")
VOICE_SERVICE_URL = os.environ.get("VOICE_SERVICE_URL", "http://service-voice:5004")

# (connect, read). Connecting is quick or hopeless; speaking a long line on a small machine is not.
# Every attempt for one line has to fit inside HEARTBEAT_STALE_SECONDS in app.py.
KOKORO_TIMEOUT_SECONDS = (3, 30)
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


def speak_kokoro(text, voice):
    response = requests.post(
        f"{VOICE_SERVICE_URL}/speech",
        json={"text": text, "voice": voice},
        timeout=KOKORO_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    return _save(response.content, "wav")


def speak_gtts(text):
    filename, path = _new_path("mp3")
    gTTS(text=text, lang="en", tld="co.uk", slow=False, timeout=GTTS_TIMEOUT_SECONDS).save(path)
    return filename


def _load_choice():
    """(settings, key for the chosen provider). The built-in voice if the database is away."""
    try:
        with db_connection() as db:
            cursor = db.cursor()
            settings = voice_config.load(cursor)
            provider = settings["provider"]
            key = voice_config.load_key(cursor, provider) if provider in voice_config.PAID else ""
            db.commit()
            return settings, key
    except Exception as e:
        logger.warning(f"Could not read the voice settings: {e}")
        return {
            "provider": voice_config.BUILT_IN,
            "voices": {voice_config.BUILT_IN: voice_config.BUILT_IN_VOICES[0]["id"]},
        }, ""


def _record(characters=0, problem=None):
    """Save what a paid attempt used, and why it failed if it did. Never stops the speech."""
    try:
        with db_connection() as db:
            cursor = db.cursor()
            if characters:
                voice_config.add_usage(cursor, characters)
            voice_config.save_problem(cursor, problem)
            db.commit()
    except Exception as e:
        logger.warning(f"Could not save the voice usage: {e}")


def speak_paid(text, settings, key):
    """Speak with the household's own ElevenLabs or Google key, or raise VoiceError."""
    provider = settings["provider"]
    voice = settings["voices"].get(provider)
    try:
        if not key or not voice:
            raise voice_cloud.VoiceError("Add a key and pick a voice to use this one.")
        if settings["used_this_month"] + len(text) > settings["monthly_limit"]:
            raise voice_cloud.VoiceError("This month's character limit has been reached.")
        audio = voice_cloud.synthesize(
            provider, key, text, voice, model=settings["elevenlabs_model"]
        )
    except voice_cloud.VoiceError as e:
        _record(problem=str(e))
        raise
    _record(characters=len(text))
    return _save(audio, "mp3")


def generate_tts(text):
    """Speak `text` into a file in AUDIO_STORAGE_PATH. Returns its filename, or None if no voice
    worked."""
    settings, key = _load_choice()
    provider = settings["provider"]
    attempts = [
        ("built-in", lambda: speak_kokoro(text, settings["voices"][voice_config.BUILT_IN])),
        ("Google Translate", lambda: speak_gtts(text)),
    ]
    if provider in voice_config.PAID:
        attempts.insert(0, (provider, lambda: speak_paid(text, settings, key)))
    elif provider == voice_config.BASIC:
        attempts.reverse()

    for name, speak in attempts:
        try:
            filename = speak()
        except Exception as e:
            logger.warning(f"The {name} voice failed: {e}")
            continue
        logger.info(f"Spoke with the {name} voice: {filename}")
        return filename
    return None
