"""Pydantic models for ALFR3D API."""

from typing import Any, Dict, List, Literal, Optional

from common import voice_config
from pydantic import BaseModel, Field, field_validator


class UserCreate(BaseModel):
    name: str
    type: str
    email: Optional[str] = ""
    about_me: Optional[str] = ""
    title: Optional[str] = ""


class ThemeUpdate(BaseModel):
    theme: str


class UserUpdate(BaseModel):
    name: Optional[str] = None
    email: Optional[str] = None
    about_me: Optional[str] = None
    title: Optional[str] = None
    type: Optional[str] = None


def _validate_stream_url(v: Optional[str]) -> Optional[str]:
    if v and not v.startswith(("rtsp://", "rtsps://")):
        raise ValueError("stream_url must start with rtsp:// or rtsps://")
    if v and len(v) > 300:
        # Stored as a Fernet token (~1.4x + overhead) in a VARCHAR(512).
        raise ValueError("stream_url must be at most 300 characters")
    return v


class DeviceCreate(BaseModel):
    name: str
    type: str
    ip: Optional[str] = "10.0.0.125"
    mac: Optional[str] = "00:00:00:00:00:00"
    user: Optional[str] = None
    stream_url: Optional[str] = None

    _validate_stream_url = field_validator("stream_url")(_validate_stream_url)


class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    ip: Optional[str] = None
    mac: Optional[str] = None
    type: Optional[str] = None
    user: Optional[str] = None
    position: Optional[Dict[str, float]] = None
    stream_url: Optional[str] = None

    _validate_stream_url = field_validator("stream_url")(_validate_stream_url)


class QuipCreate(BaseModel):
    type: str
    quips: str
    category: Optional[str] = "custom"


class QuipUpdate(BaseModel):
    type: str
    quips: str
    category: Optional[str] = "custom"


class KanjiQuoteCreate(BaseModel):
    kanji: str
    reading: str
    meaning: str
    enabled: bool = True


class KanjiQuoteUpdate(KanjiQuoteCreate):
    pass


class EnvironmentUpdate(BaseModel):
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    ip: Optional[str] = None
    temp_min: Optional[float] = None
    temp_max: Optional[float] = None
    description: Optional[str] = None
    pressure: Optional[float] = None
    humidity: Optional[float] = None
    subjective_feel: Optional[str] = None


class RoutineCreate(BaseModel):
    name: str
    time: str = "08:00:00"
    enabled: int = 1
    recurrence: str = "daily"
    actions: List[Dict[str, Any]] = []
    triggers: List[Dict[str, Any]] = []
    conditions: List[Dict[str, Any]] = []


class RoutineUpdate(BaseModel):
    name: Optional[str] = None
    time: Optional[str] = None
    enabled: Optional[int] = None
    recurrence: Optional[str] = None
    actions: Optional[List[Dict[str, Any]]] = None
    triggers: Optional[List[Dict[str, Any]]] = None
    conditions: Optional[List[Dict[str, Any]]] = None


class PersonalityUpdate(BaseModel):
    sarcasm: Optional[float] = 0.5
    formality: Optional[float] = 0.5
    warmth: Optional[float] = 0.5
    patience: Optional[float] = 1.0
    linguistic_style: Optional[str] = ""
    forbidden_words: Optional[str] = ""
    verbal_tics: Optional[str] = ""
    name: Optional[str] = "Custom"


class ContextUpdate(BaseModel):
    repeat_count: Optional[int] = None
    hour: Optional[int] = None
    weather: Optional[str] = None
    mood: Optional[str] = None
    last_error_count: Optional[int] = None


class MuteHoursUpdate(BaseModel):
    """Quiet window as "HH:MM" (24h). start > end means it crosses midnight."""

    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _valid_hhmm(cls, v):
        import re

        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("must be HH:MM (24h)")
        return v


class LLMConfigUpdate(BaseModel):
    api_key: Optional[str] = None
    usage_limit: Optional[int] = None
    model: Optional[str] = None


class VoiceConfigUpdate(BaseModel):
    """Fields left out stay as they are. `voice` and `api_key` belong to `provider`."""

    provider: Literal["alfred", "elevenlabs", "google", "basic"]
    voice: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,100}$")
    api_key: Optional[str] = Field(default=None, max_length=300, pattern=r"^[\x21-\x7e]*$")
    elevenlabs_model: Optional[str] = None
    monthly_limit: Optional[int] = Field(
        default=None, ge=voice_config.MIN_MONTHLY_LIMIT, le=voice_config.MAX_MONTHLY_LIMIT
    )


class HAControl(BaseModel):
    command: str
    params: Dict[str, Any] = {}


class HAConfig(BaseModel):
    ha_url: str
    ha_token: str


class STControl(BaseModel):
    command: str
    capability: str = "switch"
    args: List[Any] = []


class STConfig(BaseModel):
    st_pat: str


class IoTProvider(BaseModel):
    provider: str


class LinkDevice(BaseModel):
    device_id: int | None = None


class IOTDeviceControl(BaseModel):
    command: str
    params: Dict[str, Any] = {}


class FavoriteDevice(BaseModel):
    device_id: int


class ESPHomeAccept(BaseModel):
    psk: Optional[str] = None
    name: Optional[str] = None


class ESPHomeManualAdd(BaseModel):
    ip_address: str
    port: int = 6053
    psk: Optional[str] = None
    name: Optional[str] = None


class ESPHomeControl(BaseModel):
    command: str
    params: Dict[str, Any] = {}


class ESPHomeConfig(BaseModel):
    enabled: bool


class PresetApply(BaseModel):
    preset: str


class LoginRequest(BaseModel):
    username: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class ClaimAccountRequest(BaseModel):
    username: str
    password: str


class BootstrapRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class AdminResetPasswordRequest(BaseModel):
    user_id: int
    new_password: str


class UpdateStartRequest(BaseModel):
    target_tag: str
    current_password: str
