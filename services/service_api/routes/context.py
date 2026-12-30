"""Launcher-reported context signals: surface state, attention telemetry, and
situational-awareness card interactions -- plus, in the other direction, the
backend's own derived day context.

Deliberately separate from routes/devices.py or routes/music.py: this isn't
about a specific ALFR3D-owned resource, it's consumers (the React dashboard,
the Nexus Launcher) telling the backend about their own UI state/usage so
alfr3ddaemon.py's DISPLAY_RULES checks can react to it --
check_cross_surface_continuity() (surface state),
check_attention_focus()/check_wind_down_signal() (attention telemetry), and
decide_displays()'s suppression pass (card interactions).
See todo/sa/todo_cross_surface_continuity.md, todo/sa/todo_attention_telemetry.md,
todo/sa/todo_card_feedback_loop.md.

GET /context/day-context is the first downlink in the same file: Phase 1 of
todo/sa/todo_context_exchange_protocol.md, which makes each context facet owned by
whichever side has the better evidence for it. Part-of-day is backend-owned
(it comes from this household's real Morning/Bedtime routine rows), so the
Deck subscribes to it here instead of re-deriving it from a fixed clock bucket.
"""

import logging
import re
import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from common import jsonutil  # noqa: E402
from fastapi import APIRouter, Depends, HTTPException, Query

from common import db_connection, get_day_context
from common.presence_utils import summarize_online_devices
from common.day_mood import get_day_mood
from auth.dependencies import get_viewer, require_permission
from dependencies import ALFR3D_ENV_NAME, get_producer

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["context"])

# Mirrors alfr3ddaemon.SURFACE_STATE_CONFIG_KEY / ATTENTION_TELEMETRY_CONFIG_KEY -- kept in sync
# manually since service_api and service_daemon are separate deployables with no shared
# constants module today (same as NOW_PLAYING_CONFIG_KEY's own precedent).
SURFACE_STATE_CONFIG_KEY = "launcher_surface_state"
ATTENTION_TELEMETRY_CONFIG_KEY = "launcher_attention_telemetry"


def _upsert_config_json(cursor, key, value_dict):
    """UPDATE-then-INSERT-if-0-rows upsert of a JSON blob into `config`, the same pattern
    spotify_utils.save_spotify_credentials() and alfr3ddaemon._write_now_playing_config() use.
    Factored out here now that this file has two callers."""
    value = jsonutil.dumps(value_dict).decode("utf-8")
    cursor.execute("UPDATE config SET value = %s WHERE name = %s", (value, key))
    if cursor.rowcount == 0:
        cursor.execute("INSERT INTO config (name, value) VALUES (%s, %s)", (key, value))


# --- Deck context history (LF-0c, todo/sa/todo_deck_learning_stream.md) ---
#
# The two reports above overwrite one config value, so what the Deck said before the last report
# is gone. This appends a row to deck_context_history when the reported state CHANGES (battery
# bucketed to 5 %, so a slow drain is not a row a minute), and a heartbeat row when nothing has
# changed for _DECK_HEARTBEAT: that lets a held state be told from a Deck that went quiet.
# Columns the report did not carry stay NULL -- unknown, never 0/False (the tri-state rule).
_DECK_HEARTBEAT = timedelta(minutes=30)
_DECK_BATTERY_BUCKET = 5
_DECK_STATE_COLUMNS = (
    "battery_bucket",
    "is_charging",
    "dnd_active",
    "headset_connected",
    "network_type",
    "network_quality",
    "orientation",
    "active_surface",
    "top_app",
    "terminal_session_active",
    "relay_enabled",
)
_DECK_TEXT_LIMITS = {
    "network_type": 16,
    "network_quality": 32,
    "orientation": 16,
    "active_surface": 64,
    "top_app": 128,
}


def _deck_flag(value):
    return None if value is None else int(bool(value))


def _deck_text(column, value):
    return None if value is None else str(value)[: _DECK_TEXT_LIMITS[column]]


def _deck_row_from_facets(facets):
    """Flatten the cleaned facet blocks into deck_context_history's state columns."""
    power = facets.get("power", {})
    interruption = facets.get("interruption", {})
    network = facets.get("network", {})
    activity = facets.get("activity", {})
    battery = power.get("battery_percent")
    bucket = None
    if isinstance(battery, (int, float)) and not isinstance(battery, bool):
        bucket = int(max(0, min(100, battery)) // _DECK_BATTERY_BUCKET * _DECK_BATTERY_BUCKET)
    return {
        "battery_bucket": bucket,
        "is_charging": _deck_flag(power.get("is_charging")),
        "dnd_active": _deck_flag(interruption.get("dnd_active")),
        "headset_connected": _deck_flag(interruption.get("headset_connected")),
        "network_type": _deck_text("network_type", network.get("type")),
        "network_quality": _deck_text("network_quality", network.get("quality")),
        "orientation": _deck_text("orientation", facets.get("form", {}).get("orientation")),
        "active_surface": _deck_text("active_surface", activity.get("active_surface")),
        "top_app": _deck_text("top_app", activity.get("top_app")),
        "terminal_session_active": _deck_flag(activity.get("terminal_session_active")),
        "relay_enabled": _deck_flag(facets.get("speech", {}).get("relay_enabled")),
    }


def _record_deck_context(cursor, source, device_id, state, observed_at):
    """Append `state` (a dict over _DECK_STATE_COLUMNS) if it differs from this Deck's last row,
    or as a heartbeat if the last row is older than _DECK_HEARTBEAT. Returns "changed",
    "heartbeat" or None. Best effort: any database error is logged and swallowed, so recording
    history can never fail the report that triggered it."""
    try:
        cursor.execute(
            "SELECT observed_at, " + ", ".join(_DECK_STATE_COLUMNS) + " FROM deck_context_history "
            "WHERE source = %s AND device_install_id <=> %s ORDER BY observed_at DESC, id DESC "
            "LIMIT 1",
            (source, device_id),
        )
        last = cursor.fetchone()
        full = {column: state.get(column) for column in _DECK_STATE_COLUMNS}
        if last is not None:
            last_state = dict(zip(_DECK_STATE_COLUMNS, last[1:]))
            if last_state == full:
                naive = observed_at.replace(tzinfo=None)
                if naive - last[0] < _DECK_HEARTBEAT:
                    return None
                kind, heartbeat = "heartbeat", 1
            else:
                kind, heartbeat = "changed", 0
        else:
            kind, heartbeat = "changed", 0
        cursor.execute(
            "INSERT INTO deck_context_history (source, device_install_id, observed_at, "
            + ", ".join(_DECK_STATE_COLUMNS)
            + ", is_heartbeat) VALUES (%s, %s, %s, "
            + ", ".join(["%s"] * len(_DECK_STATE_COLUMNS))
            + ", %s)",
            (source, device_id, observed_at.replace(tzinfo=None))
            + tuple(full[column] for column in _DECK_STATE_COLUMNS)
            + (heartbeat,),
        )
        return kind
    except Exception as e:
        logger.error(f"Error recording deck context history: {e}")
        return None


@router.post("/context/surface-state")
async def report_surface_state(
    data: dict = None, user=Depends(require_permission("context", "surface_state"))
):
    """Upsert the launcher's currently-active surface into `config`."""
    try:
        data = data or {}
        state = {
            "active_surface": data.get("active_surface"),
            "terminal_session_active": bool(data.get("terminal_session_active", False)),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "user_id": user.id,  # whose phone: the card about it is theirs alone
        }
        with db_connection() as db:
            cursor = db.cursor()
            _upsert_config_json(cursor, SURFACE_STATE_CONFIG_KEY, state)
            _record_deck_context(
                cursor,
                "surface_state",
                None,
                {
                    "active_surface": _deck_text("active_surface", state["active_surface"]),
                    "terminal_session_active": _deck_flag(state["terminal_session_active"]),
                },
                datetime.now(timezone.utc),
            )
            db.commit()
        return {"message": "Surface state recorded"}
    except Exception as e:
        logger.error(f"Error recording surface state: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/context/attention-telemetry")
async def report_attention_telemetry(
    data: dict = None, user=Depends(require_permission("context", "attention_telemetry"))
):
    """Upsert the launcher's most recent attention-telemetry snapshot (unlock count, window
    switch count, per-category dwell time) into `config`, and also append it to
    `attention_telemetry_history` (SA-2) so check_attention_focus()/check_wind_down_signal() can
    compare against this household's own rolling distribution instead of only a fixed threshold.
    The `config` snapshot is unchanged -- this is purely an additional destination."""
    try:
        data = data or {}
        unlock_count = int(data.get("unlock_count", 0))
        switch_count = int(data.get("switch_count", 0))
        dwell_by_category_ms = data.get("dwell_by_category_ms") or {}
        window_start_ms = data.get("window_start_ms")
        window_end_ms = data.get("window_end_ms")
        reported_at = datetime.now(timezone.utc)
        snapshot = {
            "unlock_count": unlock_count,
            "switch_count": switch_count,
            "dwell_by_category_ms": dwell_by_category_ms,
            "window_start_ms": window_start_ms,
            "window_end_ms": window_end_ms,
            "reported_at": reported_at.isoformat(),
            "user_id": user.id,  # whose phone: the cards about it are theirs alone
        }
        with db_connection() as db:
            cursor = db.cursor()
            _upsert_config_json(cursor, ATTENTION_TELEMETRY_CONFIG_KEY, snapshot)
            cursor.execute(
                "INSERT INTO attention_telemetry_history "
                "(unlock_count, switch_count, dwell_by_category_ms, window_start_ms, "
                "window_end_ms, reported_at, user_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    unlock_count,
                    switch_count,
                    jsonutil.dumps(dwell_by_category_ms).decode("utf-8"),
                    window_start_ms,
                    window_end_ms,
                    reported_at,
                    user.id,
                ),
            )
            db.commit()
        return {"message": "Attention telemetry recorded"}
    except Exception as e:
        logger.error(f"Error recording attention telemetry: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# POST /api/context/device-location bounds (todo/sa/todo_device_location_reporting.md).
_LOCATION_MAX_ACCURACY_M = 20_000.0  # a fix claiming worse than 20 km is a bad reading, not data
_LOCATION_MAX_FIX_AGE_DAYS = 180  # matches cleanup_device_location_history_event's retention
_LOCATION_MAX_FUTURE_SKEW_MS = 60_000.0  # tolerate a minute of device-clock skew, no more

# Geofence -> SA-12 household_events producer (todo/sa/todo_transition_learning.md deferred
# follow-up). "Home" is a circle of this radius around the household's own `environment`
# coordinates. 3km, not a few houses' width: todo_device_location_reporting.md's Phase 0
# on-device investigation found ACCESS_COARSE_LOCATION hard-clamps every fix -- network, gps,
# fused, a fresh getCurrentLocation, all of them -- to a ~2km grid, with consecutive reads at
# the *same physical spot* landing up to ~2.2km apart. Its own conclusion: "any server-side
# geofence needs a wide band (~3km) ... or the 2km jitter will flap it." A radius smaller than
# the fixes' own accuracy (confirmed live: real production fixes came back accuracy_m=2000
# almost uniformly) makes confident "home" unreachable -- _geofence_state() can never satisfy
# `distance + accuracy_m <= radius_m` if accuracy_m alone already exceeds radius_m. First
# deploy (2026-09-11) shipped with 300m and, checked against real production data the same
# day, produced zero transitions despite a real ~13.6km trip sitting in the raw fixes -- this
# is the fix.
_HOME_GEOFENCE_RADIUS_M = 3_000.0


def _haversine_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in meters between two (lat, lon) points."""
    r = 6_371_000.0  # Earth mean radius, meters
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _geofence_state(distance_m, accuracy_m, radius_m=_HOME_GEOFENCE_RADIUS_M):
    """Classify one fix as confidently "home", confidently "away", or `None` (ambiguous --
    `accuracy_m` isn't tight enough to place the fix on one side of the radius, so the caller
    should leave the running state alone rather than flap on a noisy reading). A fix with no
    reported accuracy falls back to a plain threshold -- less confident, but still usable, the
    same tradeoff the raw "network" fixes already make elsewhere in this pipeline (see the real
    ~3h-trip density pass in todo_device_location_reporting.md)."""
    if accuracy_m is None:
        return "home" if distance_m <= radius_m else "away"
    if distance_m + accuracy_m <= radius_m:
        return "home"
    if distance_m - accuracy_m > radius_m:
        return "away"
    return None


def _compute_geofence_transitions(home, baseline_state, fixes, radius_m=_HOME_GEOFENCE_RADIUS_M):
    """Walk `fixes` (ascending by `captured_at`, each `(lat, lon, accuracy_m, captured_at)`)
    forward from `baseline_state` ("home"/"away"/`None`) and return the ordered list of
    `(verb, captured_at)` crossings -- "left_area" on home->away, "entered_area" on away->home.

    Ambiguous fixes (see `_geofence_state`) never move the state, so a run of low-accuracy
    readings near the boundary can't cause flapping. No baseline (a brand-new install's very
    first fixes) never itself counts as a transition -- there's nothing to transition *from*,
    just an initial state being established. A batch that itself spans a full round trip
    (fixes queued while offline, then flushed together) can yield more than one crossing; each
    is returned.
    """
    home_lat, home_lon = home
    transitions = []
    state = baseline_state
    for lat, lon, accuracy_m, captured_at in fixes:
        distance_m = _haversine_m(home_lat, home_lon, lat, lon)
        new_state = _geofence_state(distance_m, accuracy_m, radius_m)
        if new_state is None or new_state == state:
            continue
        if state is not None:
            verb = "left_area" if new_state == "away" else "entered_area"
            transitions.append((verb, captured_at))
        state = new_state
    return transitions


def _fetch_home_coordinates(cursor):
    """This household's own (latitude, longitude) from the `environment` row for
    `ALFR3D_ENV_NAME`, or `None` if unset. Same source table/columns as
    `service_sa.sa.routing_utils.fetch_home_coordinates()` (SA-6) -- service_api can't import
    across the service boundary, so this re-reads the same two columns directly."""
    cursor.execute(
        "SELECT latitude, longitude FROM environment WHERE name = %s", (ALFR3D_ENV_NAME,)
    )
    row = cursor.fetchone()
    if not row or row[0] is None or row[1] is None:
        return None
    return (float(row[0]), float(row[1]))


_BASELINE_LOOKBACK_FIXES = 20  # how far back to search for the last *confidently* classified fix


def _emit_geofence_transition_events(cursor, user_id, install_id, fixes):
    """Detect and record SA-12 (todo_transition_learning.md) `subject_type=user` /
    `verb=left_area|entered_area` household events from one install's just-accepted batch of
    location fixes, on the same event-stream -> `service_api._persist_household_events()` path
    every other structured producer uses (SA-11 / Branch C).

    Tracked per `client_install_id`, matching `device_location_history`'s own per-device design
    (todo_device_location_reporting.md design decision #3) -- fixes are never merged across a
    user's other devices, so a phone leaving while a tablet stays home reports as that phone's
    own transition, not the household's. `fixes` must already be sorted ascending by
    `captured_at`. Best-effort: any failure here (no home coordinates set yet, a DB hiccup, no
    Kafka producer) must never affect the location-report response the caller already
    succeeded at.
    """
    if not fixes:
        return
    try:
        home = _fetch_home_coordinates(cursor)
        if home is None:
            return

        # The single most recent prior fix is very often itself ambiguous (coarse-location
        # accuracy is commonly as wide as the geofence band itself -- see
        # _HOME_GEOFENCE_RADIUS_M's comment), so walk backward through recent history for the
        # last one that actually resolves to a confident state rather than silently losing a
        # known "away"/"home" baseline to one noisy row.
        cursor.execute(
            "SELECT latitude, longitude, accuracy_m FROM device_location_history "
            "WHERE client_install_id = %s AND captured_at < %s "
            "ORDER BY captured_at DESC LIMIT %s",
            (install_id, fixes[0][3], _BASELINE_LOOKBACK_FIXES),
        )
        baseline_state = None
        for b_lat, b_lon, b_accuracy in cursor.fetchall():
            baseline_distance = _haversine_m(home[0], home[1], float(b_lat), float(b_lon))
            candidate_state = _geofence_state(
                baseline_distance, float(b_accuracy) if b_accuracy is not None else None
            )
            if candidate_state is not None:
                baseline_state = candidate_state
                break

        transitions = _compute_geofence_transitions(home, baseline_state, fixes)
        if not transitions:
            return

        producer = get_producer()
        if not producer:
            return
        for verb, captured_at in transitions:
            producer.send(
                "event-stream",
                {
                    "id": f"geofence_{verb}_{user_id}_{install_id}_"
                    f"{captured_at.strftime('%Y%m%d%H%M%S%f')}",
                    "type": "presence",
                    "message": f"user {user_id} {verb.replace('_', ' ')}",
                    "time": captured_at.isoformat(),
                    "service": "api",
                    "subject_type": "user",
                    "subject_id": str(user_id),
                    "verb": verb,
                },
            )
        producer.flush()
    except Exception as e:  # noqa: BLE001 -- must never break the location-report response
        logger.error(f"Failed to emit geofence transition event(s): {e}")


@router.post("/context/device-location")
async def report_device_location(
    data: dict = None, user=Depends(require_permission("context", "device_location"))
):
    """Ingest a batch of approximate location fixes from one ALFR3D Deck install into
    `device_location_history`.

    Per-*device*: keyed by `client_install_id` (a stable UUID the Deck generates), never
    merged across the reporting user's other devices. `user_id` is taken from the JWT, never
    the request body. `device_id` is left NULL -- a later device-linking step ties the install
    to its arp-scan `device` row.

    No DISPLAY_RULES check reads this table yet. It remains a data-collection pipeline for
    later SA work (`check_travel()` origin, location baselines) beyond the one consumer that
    now exists: each accepted batch also feeds `_emit_geofence_transition_events()`, the SA-12
    (todo_transition_learning.md) geofence enter/exit producer. Returns
    `{"accepted": n, "rejected": m}` -- individual bad fixes are dropped, not fatal.
    """
    try:
        data = data or {}
        install_id = str(data.get("client_install_id") or "").strip()
        try:
            uuid.UUID(install_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="client_install_id must be a UUID")

        fixes = data.get("fixes")
        if not isinstance(fixes, list) or not fixes:
            raise HTTPException(status_code=400, detail="fixes must be a non-empty list")

        reported_at = datetime.now(timezone.utc)
        now_ms = reported_at.timestamp() * 1000.0
        oldest_allowed_ms = now_ms - _LOCATION_MAX_FIX_AGE_DAYS * 86_400_000.0

        rows = []
        rejected = 0
        for fix in fixes:
            if not isinstance(fix, dict):
                rejected += 1
                continue
            try:
                lat = float(fix["latitude"])
                lon = float(fix["longitude"])
                captured_ms = float(fix["captured_at_ms"])
            except (KeyError, TypeError, ValueError):
                rejected += 1
                continue
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                rejected += 1
                continue
            too_new = captured_ms > now_ms + _LOCATION_MAX_FUTURE_SKEW_MS
            if too_new or captured_ms < oldest_allowed_ms:
                rejected += 1
                continue

            accuracy = fix.get("accuracy_m")
            try:
                accuracy = float(accuracy) if accuracy is not None else None
            except (TypeError, ValueError):
                accuracy = None
            if accuracy is not None and not (0.0 <= accuracy <= _LOCATION_MAX_ACCURACY_M):
                accuracy = None

            provider = fix.get("provider")
            provider = str(provider)[:16] if provider is not None else None

            captured_at = datetime.fromtimestamp(captured_ms / 1000.0, tz=timezone.utc)
            rows.append(
                (
                    install_id,
                    int(user.id),
                    lat,
                    lon,
                    accuracy,
                    provider,
                    "deck",
                    captured_at,
                    reported_at,
                )
            )

        if rows:
            with db_connection() as db:
                cursor = db.cursor()
                cursor.executemany(
                    "INSERT INTO device_location_history "
                    "(client_install_id, user_id, latitude, longitude, accuracy_m, provider, "
                    "source, captured_at, reported_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    rows,
                )
                db.commit()
                # (lat, lon, accuracy_m, captured_at) per row -- indices 2/3/4/7 of the tuple
                # built above. Sorted defensively: a queued-while-offline batch should already
                # arrive in capture order, but the geofence walk depends on it.
                fixes_for_geofence = sorted(
                    ((r[2], r[3], r[4], r[7]) for r in rows), key=lambda f: f[3]
                )
                _emit_geofence_transition_events(cursor, user.id, install_id, fixes_for_geofence)
        return {"accepted": len(rows), "rejected": rejected}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error recording device location: {e}")
        raise HTTPException(status_code=500, detail=str(e))


_CARD_INTERACTION_ACTIONS = {
    "shown",
    "tapped",
    "dismissed",
    "expired",
    "impression",
    "acked",
    "not_useful",
}
# Why a card was "not useful" (carried in `detail`); optional, but a present value must be one.
_NOT_USEFUL_REASONS = {"wrong_time", "already_knew", "not_relevant", "other"}
_CARD_SURFACES = {"web", "deck"}
_IMPRESSION_ID = re.compile(r"^[A-Za-z0-9-]{1,36}$")
_MAX_VISIBLE_MS = 24 * 60 * 60 * 1000
_MAX_DETAIL_CHARS = 64


def _bad_request(message):
    return HTTPException(status_code=400, detail=message)


def _card_interaction_extras(data, action):
    """(surface, impression_id, visible_ms, detail) from the optional capture fields, each None
    when absent. Raises 400 for a present-but-malformed one (a client bug worth hearing about),
    and for an `impression` that lacks its id or duration."""
    surface = data.get("surface")
    if surface is not None and surface not in _CARD_SURFACES:
        raise _bad_request(f"surface must be one of {sorted(_CARD_SURFACES)}")
    impression_id = data.get("impression_id")
    if impression_id is not None and not (
        isinstance(impression_id, str) and _IMPRESSION_ID.match(impression_id)
    ):
        raise _bad_request("impression_id must be 1-36 letters, digits or dashes")
    visible_ms = data.get("visible_ms")
    if visible_ms is not None and (
        isinstance(visible_ms, bool)
        or not isinstance(visible_ms, int)
        or not 0 <= visible_ms <= _MAX_VISIBLE_MS
    ):
        raise _bad_request(f"visible_ms must be an integer 0-{_MAX_VISIBLE_MS}")
    detail = data.get("detail")
    if detail is not None:
        if not isinstance(detail, str) or len(detail) > _MAX_DETAIL_CHARS:
            raise _bad_request(f"detail must be text up to {_MAX_DETAIL_CHARS} chars")
        detail = detail.strip() or None
    if action == "not_useful" and detail is not None and detail not in _NOT_USEFUL_REASONS:
        raise _bad_request(f"a not_useful reason must be one of {sorted(_NOT_USEFUL_REASONS)}")
    if action == "impression" and (impression_id is None or visible_ms is None):
        raise _bad_request("an impression needs impression_id and visible_ms")
    return surface, impression_id, visible_ms, detail


@router.post("/context/card-interaction")
async def report_card_interaction(
    data: dict = None,
    user=Depends(require_permission("context", "card_interaction")),
    viewer=Depends(get_viewer),
):
    """Record a `card_interactions` row for one situational-awareness card
    (SA-1). Card identity is `(rule_id, subject_key)` -- see
    todo/sa/todo_card_feedback_loop.md for why that's the identity instead of
    `(mode, content_hash)`. `rule_id` is the DISPLAY_RULES id
    (`alfr3ddaemon.py`), not the card's own `mode` field -- the two aren't
    always the same (`check_gatherings`/rule id "music" and
    `check_now_playing`/rule id "now_playing" both stamp `"mode": "music"` on
    their card).

    `shown` must be reported by the consumer only after actually rendering
    the card (i.e. after any client-side truncation like
    `MAX_DISPLAY_CARDS`) -- never assumed by the daemon, which has no way to
    know what a truncated-away card's fate was.

    `user_id` always comes from the authenticated token, never the request body --
    the body field used to be trusted, but no client ever sent it, so every row landed
    with `user_id = NULL`.

    Impression capture (all optional, so older clients keep working): `surface` ("web"/"deck"),
    `impression_id` (one per card display, shared by that display's shown/tapped/dismissed rows),
    `visible_ms` and `detail` (what a tap opened). The `impression` action is sent once when a
    display ends and must carry `impression_id` and `visible_ms`: `shown` repeats every refresh and
    says nothing about how long a card was actually on screen. The suppression pass in
    service_sa ignores `impression` rows.

    A shared screen cannot answer, whoever is signed in there (403).

    Feedback semantics: `acked` is the checkmark ("got it", a mild positive that clears the card),
    `dismissed` is a swipe-away (neutral, "seen, no comment"), `not_useful` is the one clearly
    negative action, with an optional reason in `detail` (see `_NOT_USEFUL_REASONS`).
    """
    if viewer.shared:
        raise HTTPException(status_code=403, detail="Cards cannot be answered on a shared screen")
    try:
        data = data or {}
        rule_id = data.get("rule_id")
        action = data.get("action")
        if not rule_id or action not in _CARD_INTERACTION_ACTIONS:
            raise HTTPException(
                status_code=400,
                detail=f"rule_id and one of {sorted(_CARD_INTERACTION_ACTIONS)} are required",
            )
        subject_key = data.get("subject_key") or ""
        user_id = user.id
        surface, impression_id, visible_ms, detail = _card_interaction_extras(data, action)
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "INSERT INTO card_interactions "
                "(rule_id, subject_key, action, user_id, occurred_at, surface, impression_id, "
                "visible_ms, detail) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    rule_id,
                    subject_key,
                    action,
                    user_id,
                    datetime.now(timezone.utc),
                    surface,
                    impression_id,
                    visible_ms,
                    detail,
                ),
            )
            db.commit()
        return {"message": "Card interaction recorded"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error recording card interaction: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# Bumped when this payload's shape changes in a way a client must notice. Additive fields do
# NOT bump it -- clients ignore unknown keys -- so this only moves if an existing field changes
# meaning or disappears. todo/sa/todo_context_exchange_protocol.md's version-skew rule: an older
# client against a newer backend (or the reverse) degrades to its own local estimate rather
# than breaking, and a 404 from a backend too old to have this route is indistinguishable from
# a stale payload -- both mean "fall back to local."
DAY_CONTEXT_SCHEMA_VERSION = 1


def _day_context_value(ctx):
    """The facet payload shared by GET /context/day-context and GET /context/snapshot, so the
    two can never drift apart."""
    return {
        "part_of_day": ctx.part_of_day,
        "greeting": ctx.greeting,
        "is_waking_hours": ctx.is_waking_hours,
        "is_daylight": ctx.is_daylight,
        "in_wind_down": ctx.in_wind_down,
        "minutes_to_bedtime": ctx.minutes_to_bedtime,
        "wake_time": ctx.wake_time.strftime("%H:%M"),
        "bed_time": ctx.bed_time.strftime("%H:%M"),
    }


@router.get("/context/day-context")
async def get_day_context_route():
    """This household's current day context -- the backend-owned answer to "what part of the day
    is it," derived from the real Morning/Bedtime routine rows plus sunrise/sunset.

    Ungated, matching every other read route in this codebase (GET /api/weather,
    /api/environment, /api/routines, /api/events): auth/permissions.py's matrix grants *write*
    access, and a guest-typed Deck user must still be able to render a correct greeting.

    Cheap by construction -- common.day_context.get_day_context() is already ~20s-cached and
    costs one small query on a miss, so this adds no meaningful load at the Deck's 60s poll.

    `generated_at` (UTC) is what the client's staleness check compares against;
    `server_now_local` is the household's own wall clock, so a client with a skewed device clock
    can still render countdowns against the time the house actually reads.
    """
    try:
        ctx = get_day_context(ALFR3D_ENV_NAME)
        return {
            "schema_version": DAY_CONTEXT_SCHEMA_VERSION,
            **_day_context_value(ctx),
            "server_now_local": ctx.now.isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        # get_day_context() already falls back to clock-only defaults on a DB failure, so this
        # only fires on something genuinely unexpected. A 500 here is correct: the Deck treats
        # any non-200 exactly like a stale payload and uses its own local estimate.
        logger.error(f"Error building day context: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# --- GET /api/context/snapshot (todo_context_exchange_protocol.md Phase 3) ---
#
# The full downlink document: every facet the backend owns, in one envelope, each stamped with
# provenance + freshness and independently omittable. Additive to the granular endpoints
# (/weather, /routines, /music/now-playing, ...) which stay; this is the *derived-context*
# document they can't express. `day_context` is also still served by its own Phase 1 route.
CONTEXT_SNAPSHOT_SCHEMA_VERSION = 1
_NOW_PLAYING_CONFIG_KEY = "music_now_playing"


def _presence_value():
    """Who is on the network right now -- the same query the daemon's fetch_online_devices()
    runs, so the Deck reads the backend's presence answer instead of re-reasoning over a
    `getResidents` summary. Names only; device names/MACs are not exposed."""
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute(
            """
            SELECT u.username
            FROM device d
            JOIN states s ON d.state = s.id
            LEFT JOIN user u ON d.user_id = u.id
            WHERE s.state = 'online'
            """
        )
        rows = cursor.fetchall()
    summary = summarize_online_devices(rows)
    return {key: summary[key] for key in ("known_names", "known_count", "unknown_count")}


def _smarthome_online_value():
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute("SELECT name FROM smarthome_devices WHERE online = TRUE")
        names = sorted(name for (name,) in cursor.fetchall() if name)
    return {"names": names, "count": len(names)}


def _playback_value():
    """Last track the daemon persisted (no live Spotify call). A facet only when something has
    actually been observed -- absent otherwise, which the client reads as "no signal"."""
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute("SELECT value FROM config WHERE name = %s", (_NOW_PLAYING_CONFIG_KEY,))
        row = cursor.fetchone()
    if not row or not row[0]:
        return None
    return jsonutil.loads(row[0])


@router.get("/context/snapshot")
async def get_context_snapshot():
    """The backend's authoritative view of every facet it owns. Ungated, like the other read
    routes (see get_day_context_route).

    Every facet is built independently and omitted on failure or when there is nothing to say
    -- a facet that can't be built this cycle must never take the others (or the endpoint) down,
    because the Deck reads absence as "fall back to my local estimate." `source` is always
    `backend` here: a Deck must never re-report a backend-sourced facet upward (echo hazard).
    """
    now_utc = datetime.now(timezone.utc).isoformat()
    facets = {}

    def add(name, builder):
        try:
            value = builder()
        except Exception as e:
            logger.error(f"Context snapshot: {name} facet failed: {e}")
            return
        if value is not None:
            facets[name] = {"value": value, "source": "backend", "observed_at": now_utc}

    ctx = None
    try:
        ctx = get_day_context(ALFR3D_ENV_NAME)
    except Exception as e:
        logger.error(f"Context snapshot: day_context facet failed: {e}")
    if ctx is not None:
        add("day_context", lambda: _day_context_value(ctx))
        add("day_mood", lambda: get_day_mood(ctx.now))
    add("presence", _presence_value)
    add("smarthome_online", _smarthome_online_value)
    add("playback", _playback_value)

    return {
        "schema_version": CONTEXT_SNAPSHOT_SCHEMA_VERSION,
        "generated_at": now_utc,
        # Household wall clock, for clients with a skewed device clock. None only if the day
        # context itself couldn't be built.
        "server_now_local": ctx.now.isoformat() if ctx is not None else None,
        "facets": facets,
    }


# --- POST /api/context/device-snapshot (todo_context_exchange_protocol.md Phase 2) ---
#
# The uplink half of the exchange. Everything above this line is either a launcher-reported
# *event stream* (surface state, attention telemetry, location fixes) or the backend's own
# derived answer going down; this is the launcher reporting its own current *state* -- the
# facets it owns because no other part of the system can observe them at all.
#
# Mirrors alfr3ddaemon.DEVICE_CONTEXT_CONFIG_KEY, kept in sync manually for the same reason
# SURFACE_STATE_CONFIG_KEY above is (separate deployables, no shared constants module).
DEVICE_CONTEXT_CONFIG_KEY = "launcher_device_context"
DEVICE_CONTEXT_SCHEMA_VERSION = 1

# A household has a handful of Decks, not hundreds. Bounding the blob keeps one `config` row
# from growing without limit if install ids ever churn (a reinstall mints a new one), and the
# eviction is oldest-observation-first so the devices actually in use survive.
_DEVICE_CONTEXT_MAX_DEVICES = 8

# Facets the launcher owns, and the keys each carries. Anything not listed is dropped rather
# than stored -- this endpoint accepts a known shape, not arbitrary client JSON.
_DEVICE_CONTEXT_FACETS = {
    "power": ("battery_percent", "is_charging"),
    "interruption": ("dnd_active", "headset_connected"),
    "network": ("type", "quality"),
    "form": ("orientation",),  # trailing comma is load-bearing -- without it this is a str
    "activity": ("active_surface", "top_app", "terminal_session_active"),
    # Whether this Deck's PHONE SPEECH relay (Alfr3dTtsRelay) is on -- read by
    # db_utils.deck_relay_available() so an empty house still speaks when a Deck will carry it.
    "speech": ("relay_enabled",),
}


def _clean_facets(raw):
    """Keep only known facet keys, and preserve the tri-state: a key the client omitted stays
    absent rather than becoming False/0. `null` means "not known", never "no" -- the same
    discipline ContextSnapshot.isUserHome and _geofence_state() already follow, and the reason
    a consumer can distinguish "no device reported DND" from "a device reported DND is off"."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for facet, keys in _DEVICE_CONTEXT_FACETS.items():
        block = raw.get(facet)
        if not isinstance(block, dict):
            continue
        kept = {k: block[k] for k in keys if k in block and block[k] is not None}
        if kept:
            cleaned[facet] = kept
    return cleaned


@router.post("/context/device-snapshot")
async def report_device_snapshot(
    data: dict = None, _perm=Depends(require_permission("context", "device_snapshot"))
):
    """Upsert one Deck's current device context, keyed by its install id.

    Per-device rather than one shared blob (unlike surface-state/attention-telemetry above,
    which predate this and assume a single launcher): two Decks genuinely disagree -- one
    charging and one not, one in DND and one not -- and collapsing that to last-writer-wins
    would silently destroy the disagreement a consumer needs to see. Rolling N device contexts
    up into a single household answer is the *consumer's* job, with a reduce it states
    explicitly (see alfr3ddaemon._any_device_in_dnd()).
    """
    try:
        data = data or {}
        device_id = str(data.get("device_id") or "").strip()
        try:
            uuid.UUID(device_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="device_id must be a UUID")

        facets = _clean_facets(data.get("facets"))
        if not facets:
            raise HTTPException(status_code=400, detail="at least one known facet is required")

        observed_at = datetime.now(timezone.utc)
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute("SELECT value FROM config WHERE name = %s", (DEVICE_CONTEXT_CONFIG_KEY,))
            row = cursor.fetchone()
            try:
                stored = jsonutil.loads(row[0]) if row and row[0] else {}
            except jsonutil.JSONDecodeError:
                stored = {}  # a corrupt row is replaced, not propagated
            devices = stored.get("devices")
            if not isinstance(devices, dict):
                devices = {}

            devices[device_id] = {
                "facets": facets,
                "observed_at": observed_at.isoformat(),
            }

            if len(devices) > _DEVICE_CONTEXT_MAX_DEVICES:
                ordered = sorted(
                    devices.items(), key=lambda kv: kv[1].get("observed_at") or "", reverse=True
                )
                devices = dict(ordered[:_DEVICE_CONTEXT_MAX_DEVICES])

            _upsert_config_json(
                cursor,
                DEVICE_CONTEXT_CONFIG_KEY,
                {"schema_version": DEVICE_CONTEXT_SCHEMA_VERSION, "devices": devices},
            )
            _record_deck_context(
                cursor, "device_snapshot", device_id, _deck_row_from_facets(facets), observed_at
            )
            db.commit()
        return {"message": "Device context recorded"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error recording device context: {e}")
        raise HTTPException(status_code=500, detail=str(e))


_NOTIFICATION_CATEGORIES = {"message", "call"}
_NOTIFICATION_FIELD_MAX_LEN = 128


@router.post("/context/notification-event")
async def report_notification_event(
    data: dict = None, user=Depends(require_permission("context", "notification_event"))
):
    """Record one phone notification the Deck read metadata from (todo_spoken_notifications.md).

    Sender resolution against `GET /api/users` happens Deck-side, not here -- this route just
    trusts whatever `resident_id`/`sender_display` it's handed. Two things happen, both
    best-effort against the same `event-stream` -> `_persist_household_events()` path every
    other structured producer uses (SA-11 / Branch C, see `_emit_geofence_transition_events`
    above for the precedent this mirrors):

    1. Always: a `household_events` row logging who contacted this resident and how -- the
       durable, queryable log this feature exists for. `subject_id` is the resident id when
       the sender matched one, else the raw sender string itself (never scrubbed, per the
       todo's corrected scope).
    2. Only for `category == "message"`: a plain template sentence published onto the `speak`
       Kafka topic, so `service_speak`'s existing personality/LLM rewrite + TTS + `audio` event
       pipeline gives it real ALFR3D cadence -- the same pipe every other spoken line already
       uses, and `service_speak.check_mute()` already gates it for quiet hours.
       `category == "call"` deliberately skips this: `service_speak`'s pipeline round-trips
       through a ~20s poll on the Deck side, far too slow to announce a call while it's still
       ringing, so the Deck already spoke a local template itself before this call ever landed.

    Never receives (and this route has nothing to forward even if it tried) the notification
    body -- only category/app/sender metadata ever leaves the device for this feature.
    """
    try:
        data = data or {}
        category = data.get("category")
        if category not in _NOTIFICATION_CATEGORIES:
            raise HTTPException(
                status_code=400,
                detail=f"category must be one of {sorted(_NOTIFICATION_CATEGORIES)}",
            )

        app_name = str(data.get("app") or "").strip()[:_NOTIFICATION_FIELD_MAX_LEN]
        sender_raw = str(data.get("sender_raw") or "").strip()[:_NOTIFICATION_FIELD_MAX_LEN]
        if not app_name or not sender_raw:
            raise HTTPException(status_code=400, detail="app and sender_raw are required")

        sender_display = str(data.get("sender_display") or sender_raw).strip()[
            :_NOTIFICATION_FIELD_MAX_LEN
        ]
        resident_id = data.get("resident_id")
        try:
            resident_id = int(resident_id) if resident_id is not None else None
        except (TypeError, ValueError):
            resident_id = None

        verb = "messaged" if category == "message" else "called"
        subject_type = "resident" if resident_id is not None else "sender"
        subject_id = str(resident_id) if resident_id is not None else sender_raw

        producer = get_producer()
        if not producer:
            raise HTTPException(status_code=500, detail="Kafka not available")

        now = datetime.now(timezone.utc)
        producer.send(
            "event-stream",
            {
                "id": f"notif_{category}_{user.id}_{now.strftime('%Y%m%d%H%M%S%f')}",
                "type": "notification",
                "message": f"{app_name} {category} from {sender_display}",
                "time": now.isoformat(),
                "service": "api",
                "subject_type": subject_type,
                "subject_id": subject_id,
                "verb": verb,
            },
        )

        if category == "message":
            producer.send(
                "speak",
                {"text": f"New {app_name} message from {sender_display}.", "engine": "Coqui"},
            )

        producer.flush()
        return {"message": "Notification event recorded"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error recording notification event: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _ledger_entry(row):
    (key, kind, status, start, last, rows, hours, coverage, window, retention, privacy,
     readers, provenance, identity, note) = row  # fmt: skip
    return {
        "key": key,
        "kind": kind,
        "status": status,
        "capture_start": start.isoformat() if start else None,
        "last_seen": last.isoformat() if last else None,
        "rows": rows,
        "hours_with_data": hours,
        "coverage": coverage,
        "window_days": window,
        "retention_days": retention,
        "privacy": privacy,
        "readers": (
            jsonutil.loads(readers) if isinstance(readers, (str, bytes)) else (readers or [])
        ),
        "provenance": provenance,
        "identity": identity,
        "note": note,
    }


@router.get("/context/ledger")
async def get_context_ledger():
    """What the context lake actually holds: per feature and per series, whether it is captured,
    since when, how much of the last 30 days it covers, how long its source keeps it, who reads
    it and where it comes from (sa/ledger.py, written here by sa-learner after each nightly
    build). Read-only and ungated like the other read routes; it lists capture metadata, never
    values. A restricted feature (precise location) appears as `restricted` and is never built.

    Before migration 0063 is applied the table does not exist: the answer is `available: false`
    with empty lists, not an error, so the route can ship ahead of the migration.
    """
    import pymysql

    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT ledger_key, kind, status, capture_start, last_seen, row_count, "
                "hours_with_data, coverage, window_days, retention_days, privacy, readers, "
                "provenance, identity_rule, note, horizon, computed_at "
                "FROM sa_context_ledger ORDER BY kind, ledger_key"
            )
            rows = cursor.fetchall()
    except pymysql.err.ProgrammingError as e:
        if e.args and e.args[0] == 1146:  # table doesn't exist: migration 0063 not applied yet
            return {"available": False, "computed_at": None, "features": [], "series": []}
        logger.error(f"Error reading the context ledger: {e}")
        raise HTTPException(status_code=500, detail="context ledger unavailable")
    except Exception as e:
        logger.error(f"Error reading the context ledger: {e}")
        raise HTTPException(status_code=500, detail="context ledger unavailable")

    entries = [_ledger_entry(r[:15]) for r in rows]
    return {
        "available": True,
        "computed_at": rows[0][16].isoformat() if rows and rows[0][16] else None,
        "horizon": rows[0][15].isoformat() if rows and rows[0][15] else None,
        "features": [e for e in entries if e["kind"] == "feature"],
        "series": [e for e in entries if e["kind"] == "series"],
    }


# --- GET /api/context/findings: the discovery screen (sa/screen.py), read-only -------------------

FINDINGS_DEFAULT_NIGHTS = 14
FINDINGS_MAX_NIGHTS = 90
_FINDING_STATUSES = ("effect", "insufficient_evidence", "not_tested")


def _finding(row, effect_nights, nights):
    (target, feature, lag, method, status, reason, n, effect, unit, improvement, p, p_adj,
     fitted_from, fitted_to, evidence) = row  # fmt: skip
    detail = jsonutil.loads(evidence) if isinstance(evidence, (str, bytes)) else (evidence or {})
    return {
        "profile": {
            "target": target,
            "feature": None if feature == "*" else feature,
            "lag_hours": lag,
            "method": method,
            "whole_target": feature == "*",
        },
        "confidence": {
            "status": status,
            "p_adjusted": p_adj,
            "p": p,
            "improvement": improvement,
            "n": n,
            "effect_nights": effect_nights,
            "nights": nights,
        },
        "evidence": {
            "effect": effect,
            "effect_unit": unit,
            "reason": reason,
            "fitted_from": fitted_from.isoformat() if fitted_from else None,
            "fitted_to": fitted_to.isoformat() if fitted_to else None,
            "detail": detail,
        },
    }


@router.get("/context/findings")
async def get_context_findings(
    target: Optional[str] = Query(None, max_length=64),
    status: Optional[str] = Query(None, max_length=32),
    nights: int = Query(FINDINGS_DEFAULT_NIGHTS, ge=1, le=FINDINGS_MAX_NIGHTS),
):
    """What the nightly discovery screen found (sa/screen.py), in the Teach-me shape: for each
    declared target, every candidate feature and lag with its profile, confidence and evidence.

    Latest run only, `effect` rows first, then the closest `insufficient_evidence` rows by corrected
    p, so "nothing yet, closest is X" is visible. `effect_nights` / `nights` say on how many of the
    last `nights` runs the candidate was an `effect`: the screen's error rate is per target and per
    night, so a one-night flicker should read as one. Findings are household-learned state; they
    drive no card and no actuation. Read-only and ungated like `/api/context/ledger`.

    Before migration 0064 is applied the table does not exist: `available: false` with empty lists,
    not an error, so this can ship ahead of the migration.
    """
    import pymysql

    if status is not None and status not in _FINDING_STATUSES:
        raise HTTPException(status_code=400, detail=f"status must be one of {_FINDING_STATUSES}")
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute("SELECT MAX(run_date) FROM sa_covariate_findings")
            latest = cursor.fetchone()[0]
            if latest is None:
                return {"available": True, "run_date": None, "computed_at": None, "targets": []}
            cursor.execute(
                "SELECT target_key, feature_key, lag_hours, COUNT(*), SUM(status = 'effect') "
                "FROM sa_covariate_findings WHERE run_date > %s AND run_date <= %s "
                "GROUP BY target_key, feature_key, lag_hours",
                (latest - timedelta(days=nights), latest),
            )
            history = {(r[0], r[1], r[2]): (int(r[4] or 0), int(r[3])) for r in cursor.fetchall()}
            where, params = ["run_date = %s"], [latest]
            if target:
                where.append("target_key = %s")
                params.append(target)
            if status:
                where.append("status = %s")
                params.append(status)
            cursor.execute(
                "SELECT target_key, feature_key, lag_hours, method, status, reason, n, effect, "
                "effect_unit, improvement, p, p_adjusted, fitted_from, fitted_to, evidence, "
                f"computed_at FROM sa_covariate_findings WHERE {' AND '.join(where)} "
                "ORDER BY target_key, FIELD(status, 'effect', 'insufficient_evidence', "
                "'not_tested'), p_adjusted IS NULL, p_adjusted, improvement DESC, feature_key, "
                "lag_hours",
                params,
            )
            rows = cursor.fetchall()
    except pymysql.err.ProgrammingError as e:
        if e.args and e.args[0] == 1146:  # table doesn't exist: migration 0064 not applied yet
            return {"available": False, "run_date": None, "computed_at": None, "targets": []}
        logger.error(f"Error reading the covariate findings: {e}")
        raise HTTPException(status_code=500, detail="covariate findings unavailable")
    except Exception as e:
        logger.error(f"Error reading the covariate findings: {e}")
        raise HTTPException(status_code=500, detail="covariate findings unavailable")

    targets = {}
    for r in rows:
        effect_nights, seen = history.get((r[0], r[1], r[2]), (0, 1))
        targets.setdefault(r[0], []).append(_finding(r[:15], effect_nights, seen))
    return {
        "available": True,
        "run_date": latest.isoformat(),
        "computed_at": rows[0][15].isoformat() if rows and rows[0][15] else None,
        "window_nights": nights,
        "targets": [
            {
                "target": key,
                "effects": sum(1 for f in found if f["confidence"]["status"] == "effect"),
                "findings": found,
            }
            for key, found in targets.items()
        ],
    }


# --- GET /api/context/teach-me: the visible user model (sa_profiles + sa_inferences), read-only ---

TEACH_ME_DEFAULT_DAYS = 14
TEACH_ME_MAX_DAYS = 90


def _json_value(value):
    if isinstance(value, (str, bytes)):
        try:
            return jsonutil.loads(value)
        except jsonutil.JSONDecodeError:
            return None
    return value


def _iso(value):
    return value.isoformat() if value is not None else None


def _teach_profile(row, include_params):
    (learner, version, subject_type, subject_id, signal, params, n_eff, coverage, quality,
     stability, fitted_from, fitted_to, computed_at) = row  # fmt: skip
    params = _json_value(params)
    evidence = {
        "fitted_from": _iso(fitted_from),
        "fitted_to": _iso(fitted_to),
        "computed_at": _iso(computed_at),
    }
    if include_params:
        evidence["params"] = params
    else:
        evidence["param_keys"] = sorted(params) if isinstance(params, dict) else []
    return {
        "profile": {
            "learner": learner,
            "learner_version": version,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "signal": signal,
        },
        # The stored components, not a combined number: sa/confidence.py multiplies them with a
        # sufficiency term that is not stored, so a single figure here would be invented.
        "confidence": {
            "n_eff": n_eff,
            "coverage": coverage,
            "source_quality": quality,
            "stability": stability,
        },
        "evidence": evidence,
    }


def _teach_inference(row):
    (layer, kind, subject_type, subject_id, signal, context, window_start, window_end, observed,
     expected, probability, surprise, confidence, n_eff, evidence, learner,
     computed_at) = row  # fmt: skip
    return {
        "profile": {
            "layer": layer,
            "kind": kind,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "signal": signal,
            "learner": learner,
            "window_start": _iso(window_start),
            "window_end": _iso(window_end),
        },
        "confidence": {
            "probability": probability,
            "surprise_bits": surprise,
            "confidence": confidence,
            "n_eff": n_eff,
        },
        "evidence": {
            "observed": _json_value(observed),
            "expected": _json_value(expected),
            "context": _json_value(context),
            "because": _json_value(evidence),
            "computed_at": _iso(computed_at),
        },
    }


@router.get("/context/teach-me")
async def get_teach_me(
    learner: Optional[str] = Query(None, max_length=48),
    subject_type: Optional[str] = Query(None, max_length=16),
    signal: Optional[str] = Query(None, max_length=48),
    days: int = Query(TEACH_ME_DEFAULT_DAYS, ge=1, le=TEACH_ME_MAX_DAYS),
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    include_params: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    _user=Depends(require_permission("context", "teach_me")),
):
    """What Alfr3d has learned about the household, in the Teach-me shape (profile, confidence,
    evidence): the learners' fitted profiles (`sa_profiles`) and the scored inferences of the last
    `days` days (`sa_inferences`), newest first.

    Owner only (`context` / `teach_me` is technoking-only; a resident or guest gets 403): learned
    state describes people's routines. Read-only: it reads two tables and writes nothing, drives
    no card and no actuation. A profile's `params` can be large, so they are returned only with
    `include_params=true`; otherwise just their top-level keys. Confidence is reported as the stored
    components, never a combined figure. `min_confidence` filters inferences only.
    """
    import pymysql

    p_where, p_params = [], []
    i_where, i_params = ["computed_at >= DATE_SUB(UTC_TIMESTAMP(), INTERVAL %s DAY)"], [days]
    i_where.append("COALESCE(confidence, 0) >= %s")
    i_params.append(min_confidence)
    for column, value in (
        ("learner", learner),
        ("subject_type", subject_type),
        ("`signal`", signal),
    ):
        if value:
            p_where.append(f"{column} = %s")
            p_params.append(value)
            i_where.append(f"{column} = %s")
            i_params.append(value)
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT learner, learner_version, subject_type, subject_id, `signal`, params, "
                "n_eff, coverage, source_quality, stability, fitted_from, fitted_to, computed_at "
                f"FROM sa_profiles {'WHERE ' + ' AND '.join(p_where) if p_where else ''} "
                "ORDER BY learner, subject_type, subject_id, `signal` LIMIT %s",
                p_params + [limit],
            )
            profiles = cursor.fetchall()
            cursor.execute(
                "SELECT layer, kind, subject_type, subject_id, `signal`, context, window_start, "
                "window_end, observed, expected, probability, surprise, confidence, n_eff, "
                f"evidence, learner, computed_at FROM sa_inferences WHERE {' AND '.join(i_where)} "
                "ORDER BY computed_at DESC, id DESC LIMIT %s",
                i_params + [limit],
            )
            inferences = cursor.fetchall()
    except pymysql.err.ProgrammingError as e:
        if e.args and e.args[0] == 1146:
            return {"available": False, "profiles": [], "inferences": []}
        logger.error(f"Error reading the teach-me model: {e}")
        raise HTTPException(status_code=500, detail="learned model unavailable")
    except Exception as e:
        logger.error(f"Error reading the teach-me model: {e}")
        raise HTTPException(status_code=500, detail="learned model unavailable")

    return {
        "available": True,
        "window_days": days,
        "profiles": [_teach_profile(r, include_params) for r in profiles],
        "inferences": [_teach_inference(r) for r in inferences],
    }
