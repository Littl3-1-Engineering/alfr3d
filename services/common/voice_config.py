"""The household's choice of voice, shared by service-api (which edits it) and service-speak.

Kept in the `config` table: one JSON row of settings, one encrypted row per paid provider's key,
one row counting this month's paid characters, and one holding the last paid-voice problem.
"""

import logging
from datetime import datetime, timezone

from common import jsonutil, secrets_utils

logger = logging.getLogger(__name__)

BUILT_IN = "alfred"
ELEVENLABS = "elevenlabs"
GOOGLE = "google"
BASIC = "basic"
PAID = (ELEVENLABS, GOOGLE)
PROVIDERS = (BUILT_IN, *PAID, BASIC)

# Kokoro's British voices.
BUILT_IN_VOICES = (
    {"id": "bm_lewis", "name": "Lewis", "gender": "male"},
    {"id": "bm_fable", "name": "Fable", "gender": "male"},
    {"id": "bm_george", "name": "George", "gender": "male"},
    {"id": "bm_daniel", "name": "Daniel", "gender": "male"},
    {"id": "bf_alice", "name": "Alice", "gender": "female"},
    {"id": "bf_emma", "name": "Emma", "gender": "female"},
    {"id": "bf_isabella", "name": "Isabella", "gender": "female"},
    {"id": "bf_lily", "name": "Lily", "gender": "female"},
)
ELEVENLABS_MODELS = (
    {"id": "eleven_flash_v2_5", "name": "Flash (lower cost)"},
    {"id": "eleven_v3", "name": "Version 3 (most expressive, about twice the cost)"},
)

DEFAULT_MONTHLY_LIMIT = 100_000
MIN_MONTHLY_LIMIT = 1_000
MAX_MONTHLY_LIMIT = 10_000_000

_SETTINGS_ROW = "voice_settings"
_USAGE_ROW = "voice_usage"
_PROBLEM_ROW = "voice_problem"


def _key_row(provider):
    if provider not in PAID:
        raise ValueError(f"{provider} has no key")
    return f"voice_key_{provider}"


def _read(cursor, *names):
    placeholders = ", ".join(["%s"] * len(names))
    cursor.execute(f"SELECT name, value FROM config WHERE name IN ({placeholders})", names)
    return {row[0]: row[1] for row in cursor.fetchall()}


def _write(cursor, name, value):
    # `config.name` has no unique index, so an upsert would add a second row.
    cursor.execute("SELECT 1 FROM config WHERE name = %s LIMIT 1", (name,))
    if cursor.fetchone():
        cursor.execute("UPDATE config SET value = %s WHERE name = %s", (value, name))
    else:
        cursor.execute("INSERT INTO config (name, value) VALUES (%s, %s)", (name, value))


def _parse(raw):
    try:
        data = jsonutil.loads(raw) if raw else {}
    except (ValueError, TypeError):
        data = {}
    return data if isinstance(data, dict) else {}


def _encode(data):
    return jsonutil.dumps(data).decode()


def this_month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def load(cursor):
    """Everything about the voice except the keys themselves, with defaults filled in."""
    rows = _read(cursor, _SETTINGS_ROW, _USAGE_ROW, _PROBLEM_ROW, *map(_key_row, PAID))
    saved = _parse(rows.get(_SETTINGS_ROW))
    usage = _parse(rows.get(_USAGE_ROW))
    voices = saved.get("voices") if isinstance(saved.get("voices"), dict) else {}
    provider = saved.get("provider")
    return {
        "provider": provider if provider in PROVIDERS else BUILT_IN,
        "voices": {BUILT_IN: BUILT_IN_VOICES[0]["id"], **voices},
        "elevenlabs_model": saved.get("elevenlabs_model") or ELEVENLABS_MODELS[0]["id"],
        "monthly_limit": saved.get("monthly_limit") or DEFAULT_MONTHLY_LIMIT,
        "used_this_month": usage.get("characters", 0) if usage.get("month") == this_month() else 0,
        "keys_set": [p for p in PAID if rows.get(_key_row(p))],
        "problem": _parse(rows.get(_PROBLEM_ROW)).get("message"),
    }


def save(cursor, settings):
    kept = ("provider", "voices", "elevenlabs_model", "monthly_limit")
    _write(cursor, _SETTINGS_ROW, _encode({k: settings[k] for k in kept}))


def load_key(cursor, provider):
    """The provider's API key in the clear, or "" when none is saved. Never send it to a client."""
    return secrets_utils.decrypt_or_plaintext(
        _read(cursor, _key_row(provider)).get(_key_row(provider)) or ""
    )


def save_key(cursor, provider, api_key):
    _write(cursor, _key_row(provider), secrets_utils.encrypt(api_key) if api_key else "")


def add_usage(cursor, characters):
    """Count characters sent to a paid voice. Only service-speak's one consumer thread calls it."""
    usage = _parse(_read(cursor, _USAGE_ROW).get(_USAGE_ROW))
    month = this_month()
    used = usage.get("characters", 0) if usage.get("month") == month else 0
    _write(cursor, _USAGE_ROW, _encode({"month": month, "characters": used + characters}))


def save_problem(cursor, message):
    """Why the paid voice was last skipped, for the settings screen. None clears it."""
    _write(cursor, _PROBLEM_ROW, _encode({"message": message}) if message else "")
