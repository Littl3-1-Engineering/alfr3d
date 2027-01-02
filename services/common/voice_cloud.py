"""Paid voices a household can use with its own key: ElevenLabs and Google Chirp 3 HD.

Keys travel in headers, never in a URL, so they can't end up in a log or an error message.
"""

import base64

import requests

from common.voice_config import ELEVENLABS, GOOGLE

_ELEVENLABS_API = "https://api.elevenlabs.io"
_GOOGLE_API = "https://texttospeech.googleapis.com/v1"
_GOOGLE_LANGUAGE = "en-GB"
_LABEL = {ELEVENLABS: "ElevenLabs", GOOGLE: "Google"}
_MAX_VOICE_PAGES = 5

LIST_TIMEOUT_SECONDS = (3, 10)
SPEAK_TIMEOUT_SECONDS = (3, 20)


class VoiceError(Exception):
    """The provider can't be used right now. The message is written for the person at home."""


def _call(provider, method, url, **kwargs):
    label = _LABEL[provider]
    try:
        response = requests.request(method, url, **kwargs)
    except requests.RequestException:
        raise VoiceError(f"{label} can't be reached.") from None
    if response.ok:
        return response
    detail = response.text[:2000].lower()
    if provider == ELEVENLABS and "quota_exceeded" in detail:
        raise VoiceError("Your ElevenLabs plan has no characters left.")
    if provider == ELEVENLABS and "missing_permissions" in detail:
        raise VoiceError(
            "The ElevenLabs key needs permission for Text to Speech and for reading Voices."
        )
    if provider == GOOGLE and ("service_disabled" in detail or "api_key_service_blocked" in detail):
        raise VoiceError("Turn on the Cloud Text-to-Speech API for this Google key.")
    if response.status_code in (401, 403) or "api_key_invalid" in detail:
        raise VoiceError(f"{label} didn't accept the key.")
    if response.status_code == 402:
        raise VoiceError(f"Your {label} plan doesn't include this voice.")
    if response.status_code == 404:
        raise VoiceError(f"{label} no longer has the chosen voice. Pick another one.")
    if response.status_code == 429:
        raise VoiceError(f"{label} says the limit for this key has been reached.")
    raise VoiceError(f"{label} answered with an error ({response.status_code}).")


def _json(provider, response):
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise VoiceError(f"{_LABEL[provider]} sent an answer that couldn't be read.")
    return data


def _elevenlabs_voices(api_key):
    voices, token = [], None
    for _ in range(_MAX_VOICE_PAGES):
        params = {"page_size": 100, "include_total_count": "false"}
        if token:
            params["next_page_token"] = token
        response = _call(
            ELEVENLABS,
            "GET",
            f"{_ELEVENLABS_API}/v2/voices",
            params=params,
            headers={"xi-api-key": api_key},
            timeout=LIST_TIMEOUT_SECONDS,
        )
        page = _json(ELEVENLABS, response)
        for voice in page.get("voices") or []:
            labels = voice.get("labels") or {}
            voices.append(
                {
                    "id": voice["voice_id"],
                    "name": voice.get("name") or voice["voice_id"],
                    "gender": labels.get("gender"),
                    "accent": labels.get("accent"),
                }
            )
        token = page.get("next_page_token")
        if not page.get("has_more") or not token:
            break
    return voices


def _google_voices(api_key):
    response = _call(
        GOOGLE,
        "GET",
        f"{_GOOGLE_API}/voices",
        params={"languageCode": _GOOGLE_LANGUAGE},
        headers={"X-goog-api-key": api_key},
        timeout=LIST_TIMEOUT_SECONDS,
    )
    return [
        {
            "id": voice["name"],
            "name": voice["name"].rsplit("-", 1)[-1],
            "gender": (voice.get("ssmlGender") or "").lower() or None,
            "accent": "british",
        }
        for voice in _json(GOOGLE, response).get("voices") or []
        if "-Chirp3-HD-" in voice["name"]
    ]


def list_voices(provider, api_key):
    """The voices this key can use, British ones first, then by name."""
    voices = {ELEVENLABS: _elevenlabs_voices, GOOGLE: _google_voices}[provider](api_key)
    return sorted(
        voices, key=lambda v: ((v["accent"] or "").lower() != "british", v["name"].lower())
    )


def default_voice(voices):
    """Something Alfred could pass for: a British man, else the first voice there is."""
    for voice in voices:
        british = (voice["accent"] or "").lower() == "british"
        if british and (voice["gender"] or "").lower() == "male":
            return voice["id"]
    return voices[0]["id"] if voices else None


def synthesize(provider, api_key, text, voice, model=None):
    """`text` as MP3 bytes."""
    if provider == ELEVENLABS:
        return _call(
            ELEVENLABS,
            "POST",
            f"{_ELEVENLABS_API}/v1/text-to-speech/{voice}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": api_key},
            json={"text": text, "model_id": model},
            timeout=SPEAK_TIMEOUT_SECONDS,
        ).content
    response = _call(
        GOOGLE,
        "POST",
        f"{_GOOGLE_API}/text:synthesize",
        headers={"X-goog-api-key": api_key},
        json={
            "input": {"text": text},
            "voice": {"languageCode": _GOOGLE_LANGUAGE, "name": voice},
            "audioConfig": {"audioEncoding": "MP3"},
        },
        timeout=SPEAK_TIMEOUT_SECONDS,
    )
    return base64.b64decode(_json(GOOGLE, response).get("audioContent") or "")
