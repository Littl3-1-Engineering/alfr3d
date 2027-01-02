"""Which voice Alfred speaks with, and the household's own keys for the paid ones."""

import logging

import pymysql
from fastapi import APIRouter, Depends, HTTPException

from auth.dependencies import require_permission
from common import voice_cloud, voice_config
from dependencies import db_connection, get_producer
from models import VoiceConfigUpdate

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["voice"])

TEST_LINE = "Good evening. This is how I will sound from now on."


def _describe(settings):
    """What a client may see: which keys exist, never the keys."""
    return {
        "provider": settings["provider"],
        "voices": settings["voices"],
        "elevenlabs_model": settings["elevenlabs_model"],
        "elevenlabs_models": voice_config.ELEVENLABS_MODELS,
        "built_in_voices": voice_config.BUILT_IN_VOICES,
        "keys_set": settings["keys_set"],
        "monthly_limit": settings["monthly_limit"],
        "used_this_month": settings["used_this_month"],
        "problem": settings["problem"],
    }


def _database_error(e):
    logger.error(f"Voice settings database error: {e}")
    return HTTPException(status_code=500, detail="Voice settings are unavailable right now.")


def _load(key_for=None):
    with db_connection() as db:
        cursor = db.cursor()
        settings = voice_config.load(cursor)
        key = voice_config.load_key(cursor, key_for) if key_for in voice_config.PAID else ""
        db.commit()
        return settings, key


@router.get("/voice/config")
def get_voice_config():
    try:
        return _describe(_load()[0])
    except pymysql.Error as e:
        raise _database_error(e)


@router.get("/voice/{provider}/voices")
def get_provider_voices(provider: str, _perm=Depends(require_permission("voice", "list"))):
    """The voices to choose from. Paid providers are asked with the saved key."""
    if provider == voice_config.BUILT_IN:
        return voice_config.BUILT_IN_VOICES
    if provider not in voice_config.PAID:
        raise HTTPException(status_code=404, detail="Unknown voice provider")
    try:
        key = _load(key_for=provider)[1]
    except pymysql.Error as e:
        raise _database_error(e)
    if not key:
        raise HTTPException(status_code=400, detail="Add a key first.")
    try:
        return voice_cloud.list_voices(provider, key)
    except voice_cloud.VoiceError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.put("/voice/config")
def update_voice_config(
    data: VoiceConfigUpdate, _perm=Depends(require_permission("voice", "update"))
):
    """Switch voice. A new key is tried with its provider before it is saved."""
    provider = data.provider
    paid = provider in voice_config.PAID
    models = {m["id"] for m in voice_config.ELEVENLABS_MODELS}
    if data.elevenlabs_model is not None and data.elevenlabs_model not in models:
        raise HTTPException(status_code=400, detail="Unknown ElevenLabs model")
    if provider == voice_config.BUILT_IN and data.voice is not None:
        if data.voice not in {v["id"] for v in voice_config.BUILT_IN_VOICES}:
            raise HTTPException(status_code=400, detail="Unknown voice")

    try:
        settings, saved_key = _load(key_for=provider)
        voice = data.voice or settings["voices"].get(provider)
        if paid:
            if not (data.api_key or saved_key):
                raise HTTPException(status_code=400, detail="This voice needs an API key.")
            if data.api_key or not voice:
                voice = _check_key(provider, data.api_key or saved_key, voice)

        with db_connection() as db:
            cursor = db.cursor()
            settings = voice_config.load(cursor)
            settings["provider"] = provider
            if voice:
                settings["voices"][provider] = voice
            if data.elevenlabs_model:
                settings["elevenlabs_model"] = data.elevenlabs_model
            if data.monthly_limit:
                settings["monthly_limit"] = data.monthly_limit
            voice_config.save(cursor, settings)
            if paid and data.api_key:
                voice_config.save_key(cursor, provider, data.api_key)
            voice_config.save_problem(cursor, None)
            settings = voice_config.load(cursor)
            db.commit()
        return _describe(settings)
    except pymysql.Error as e:
        raise _database_error(e)


def _check_key(provider, key, voice):
    """Prove the key works. Returns `voice` if the key can use it, else a sensible first choice."""
    try:
        voices = voice_cloud.list_voices(provider, key)
    except voice_cloud.VoiceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if voice in {v["id"] for v in voices}:
        return voice
    first = voice_cloud.default_voice(voices)
    if first is None:
        raise HTTPException(
            status_code=400, detail="This account has no voices yet. Add one there, then try again."
        )
    return first


@router.delete("/voice/{provider}/key")
def delete_voice_key(provider: str, _perm=Depends(require_permission("voice", "update"))):
    """Forget a key. If its voice was in use, Alfred goes back to the built-in one."""
    if provider not in voice_config.PAID:
        raise HTTPException(status_code=404, detail="Unknown voice provider")
    try:
        with db_connection() as db:
            cursor = db.cursor()
            voice_config.save_key(cursor, provider, "")
            settings = voice_config.load(cursor)
            if settings["provider"] == provider:
                settings["provider"] = voice_config.BUILT_IN
                voice_config.save(cursor, settings)
                voice_config.save_problem(cursor, None)
            settings = voice_config.load(cursor)
            db.commit()
        return _describe(settings)
    except pymysql.Error as e:
        raise _database_error(e)


@router.post("/voice/test")
def test_voice(_perm=Depends(require_permission("voice", "test"))):
    """Say one line with the saved voice, wherever Alfred normally speaks."""
    producer = get_producer()
    if not producer:
        raise HTTPException(status_code=503, detail="Alfred can't speak right now.")
    producer.send(
        "speak", {"text": TEST_LINE, "skip_personality": True, "bypass_sleeping_gate": True}
    )
    producer.flush()
    return {"message": "Speaking"}
