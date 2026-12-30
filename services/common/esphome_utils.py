"""ESPHome integration: mDNS discovery + native API client (Noise-encrypted, port 6053 default).

Not registered in `common/__init__.py`'s eager import list (unlike ha_utils/st_utils) --
aioesphomeapi/zeroconf are heavier, newer dependencies than the rest of this package's imports,
and every service that does `from common import X` triggers `common/__init__.py` in full. Callers
use `from common import esphome_utils` directly; Python's import system resolves that as a
submodule import even without an `__init__.py` entry. See todo/todo_esphome.md Design section 2.

Unlike ha_utils.py/st_utils.py, this module is not purely synchronous: aioesphomeapi is
asyncio-only. Functions ending in `_async` are the core implementation and are meant to be
`await`-ed directly from service_api's FastAPI routes (already inside a running event loop).
Functions without that suffix are synchronous, safe to call from service_device's blocking Kafka
consumer loop the same way ha_utils/st_utils functions are; internally they wrap the async core
with `asyncio.run()`. Discovery itself uses zeroconf's sync API and needs no event loop at all.

Phase 5 (see "Push (persistent, Phase 5)" below) adds a third calling convention:
`start_push_state_thread()` is a synchronous entry point service_device's main thread calls once
at startup, which spins up its own dedicated background thread running its own asyncio event loop
(`asyncio.run`) for the lifetime of the process -- required because aioesphomeapi's persistent
connections need a long-lived event loop, which doesn't fit the per-message `asyncio.run()` calls
the rest of this module uses for one-shot sync/control operations.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime, timezone

from . import jsonutil
import pymysql
from aioesphomeapi import APIClient, FanSpeed, LockCommand, MediaPlayerCommand, ReconnectLogic
from zeroconf import ServiceBrowser, Zeroconf

from .db_pool import get_connection
from . import secrets_utils
from .device_commands import record_device_command

logger = logging.getLogger("ESPHomeLog")

ESPHOME_SERVICE_TYPE = "_esphomelib._tcp.local."
DEFAULT_PORT = 6053

# aioesphomeapi EntityInfo subclass name -> ALFR3D device_type. Matches the domain list
# ha_utils.get_ha_devices() already filters to (migration_007_device_types_expansion.sql).
_ENTITY_DOMAIN_MAP = {
    "SwitchInfo": "switch",
    "LightInfo": "light",
    "FanInfo": "fan",
    "ClimateInfo": "climate",
    "CoverInfo": "cover",
    "LockInfo": "lock",
    "MediaPlayerInfo": "media_player",
    "SensorInfo": "sensor",
    "BinarySensorInfo": "binary_sensor",
    "CameraInfo": "camera",
}


# --- Config -------------------------------------------------------------------------------


def get_esphome_config():
    db = None
    try:
        db = get_connection()
        cursor = db.cursor()
        config = {}
        cursor.execute("SELECT name, value FROM config WHERE name = 'esphome_enabled'")
        for row in cursor.fetchall():
            config[row[0]] = row[1]
        return config
    except pymysql.Error as e:
        logger.error(f"Database error fetching ESPHome config: {e}")
        if db:
            db.rollback()
        return {}
    finally:
        if db:
            db.close()


def is_esphome_enabled():
    config = get_esphome_config()
    return config.get("esphome_enabled", "true") == "true"


def save_esphome_enabled(enabled):
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "UPDATE config SET value = %s WHERE name = 'esphome_enabled'",
        ("true" if enabled else "false",),
    )
    db.commit()
    db.close()
    return True


# --- Discovery (sync, zeroconf) ------------------------------------------------------------


class _DiscoveryListener:
    def __init__(self):
        self.found = {}

    def add_service(self, zc, service_type, name):
        self._update(zc, service_type, name)

    def update_service(self, zc, service_type, name):
        self._update(zc, service_type, name)

    def remove_service(self, zc, service_type, name):
        pass

    def _update(self, zc, service_type, name):
        info = zc.get_service_info(service_type, name)
        if info is None:
            return
        addresses = info.parsed_addresses()
        if not addresses:
            return
        hostname = (info.server or name).rstrip(".")
        self.found[hostname] = {
            "hostname": hostname,
            "ip_address": addresses[0],
            "port": info.port or DEFAULT_PORT,
            "name": name.split(f".{service_type}")[0],
        }


def discover_esphome_nodes(timeout=8):
    """Blocking mDNS scan for ESPHome nodes on the LAN. Upserts esphome_nodes rows but never
    sets accepted=TRUE itself -- see migration_019_esphome.sql's comment and
    todo/todo_esphome.md Design section 1 (mDNS discovery isn't account-scoped like HA/ST, so
    nodes must not auto-link)."""
    listener = _DiscoveryListener()
    zc = Zeroconf()
    try:
        ServiceBrowser(zc, ESPHOME_SERVICE_TYPE, listener)
        time.sleep(timeout)
    finally:
        zc.close()

    nodes = list(listener.found.values())
    if not nodes:
        return []

    db = get_connection()
    cursor = db.cursor()
    for node in nodes:
        cursor.execute(
            """
            INSERT INTO esphome_nodes (hostname, ip_address, port, name)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                ip_address = VALUES(ip_address),
                port = VALUES(port),
                name = COALESCE(name, VALUES(name)),
                last_seen = CURRENT_TIMESTAMP
            """,
            (node["hostname"], node["ip_address"], node["port"], node["name"]),
        )
    db.commit()
    db.close()

    logger.info(f"ESPHome discovery found {len(nodes)} node(s)")
    return nodes


def get_esphome_nodes(accepted=None):
    db = get_connection()
    cursor = db.cursor()
    if accepted is None:
        cursor.execute(
            "SELECT id, hostname, ip_address, port, name, accepted, last_seen "
            "FROM esphome_nodes ORDER BY hostname"
        )
    else:
        cursor.execute(
            "SELECT id, hostname, ip_address, port, name, accepted, last_seen "
            "FROM esphome_nodes WHERE accepted = %s ORDER BY hostname",
            (accepted,),
        )
    rows = cursor.fetchall()
    db.close()
    return [
        {
            "id": r[0],
            "hostname": r[1],
            "ip_address": r[2],
            "port": r[3],
            "name": r[4],
            "accepted": bool(r[5]),
            "last_seen": r[6].isoformat() if r[6] else None,
        }
        for r in rows
    ]


def remove_esphome_node(hostname):
    """Removes a node entirely: its esphome_nodes row and any synced entities. Discovery will
    re-surface it (as unaccepted) if it's still broadcasting on the LAN."""
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "DELETE FROM smarthome_devices WHERE source = 'esphome' AND esp_entity_id LIKE %s",
        (f"{hostname}:%",),
    )
    cursor.execute("DELETE FROM esphome_nodes WHERE hostname = %s", (hostname,))
    db.commit()
    db.close()
    return True


# --- Client (async core) -------------------------------------------------------------------


async def _fetch_node_snapshot(host, port, psk, connect_timeout=10, state_settle=2):
    """Connect, fetch device info + entity list, and collect the initial state push burst.

    NOTE: sleeping `state_settle` seconds to catch pushed states is a pragmatic v1 shortcut --
    a persistent connection (todo/todo_esphome.md Design section 2, Phase B) would remove the
    need for this by keeping states current via subscribe_states() continuously instead of a
    connect/snapshot/disconnect cycle every sync."""
    client = APIClient(host, port, password=None, noise_psk=psk or None)
    states = {}

    def on_state(state):
        states[state.key] = state

    await asyncio.wait_for(client.connect(login=True), timeout=connect_timeout)
    try:
        device_info = await client.device_info()
        entities, _services = await client.list_entities_services()
        client.subscribe_states(on_state)
        await asyncio.sleep(state_settle)
        return device_info, entities, states
    finally:
        await client.disconnect()


async def test_esphome_node_async(host, port, psk):
    try:
        device_info, entities, _states = await _fetch_node_snapshot(host, port, psk)
        return True, f"Connected ({len(entities)} entities)", device_info, entities
    except Exception as e:
        # str(e) is empty for some exceptions (e.g. a bare asyncio.TimeoutError from the
        # connect_timeout in _fetch_node_snapshot), which otherwise surfaces as a blank
        # "Failed to accept node: " alert in Integrations.jsx -- fall back to the exception's
        # own type name so there's always something to show.
        message = str(e) or type(e).__name__
        logger.error(f"Error connecting to ESPHome node {host}: {message}")
        return False, message, None, []


async def accept_esphome_node_async(hostname, psk=None, name=None):
    """Validate connectivity to a discovered node, then mark it accepted and do an initial
    entity sync. Returns (success, message, device_info)."""
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "SELECT ip_address, port FROM esphome_nodes WHERE hostname = %s",
        (hostname,),
    )
    row = cursor.fetchone()
    db.close()
    if not row:
        return False, "Node not found -- run discovery first", None

    ip_address, port = row
    host = ip_address or hostname

    success, message, device_info, entities = await test_esphome_node_async(host, port, psk)
    if not success:
        return False, message, None

    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        """
        UPDATE esphome_nodes
        SET accepted = TRUE, psk = %s, name = COALESCE(%s, name), accepted_at = CURRENT_TIMESTAMP
        WHERE hostname = %s
        """,
        (secrets_utils.encrypt(psk) if psk else psk, name, hostname),
    )
    db.commit()
    db.close()

    _upsert_node_entities(hostname, device_info, entities, {})
    return True, message, device_info


async def add_esphome_node_manual_async(ip_address, port=DEFAULT_PORT, psk=None, name=None):
    """Manual fallback for onboarding a node by IP when mDNS can't reach it (client isolation on
    the Wi-Fi, a VLAN, an AP that blocks multicast -- discover_esphome_nodes() finds nothing in
    that case, with no way to link the node otherwise). Connects directly to read the node's own
    hostname from its device_info(), upserts an esphome_nodes row exactly as discovery would have
    (same hostname it would get via mDNS, so entity IDs/sync behave identically either way), then
    hands off to accept_esphome_node_async() -- every downstream function (sync, control, push
    state) is keyed on hostname, not IP, so this avoids a second accept/sync code path."""
    success, message, device_info, _entities = await test_esphome_node_async(ip_address, port, psk)
    if not success:
        return False, message, None

    hostname = f"{device_info.name}.local"

    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        """
        INSERT INTO esphome_nodes (hostname, ip_address, port, name)
        VALUES (%s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            ip_address = VALUES(ip_address),
            port = VALUES(port),
            last_seen = CURRENT_TIMESTAMP
        """,
        (hostname, ip_address, port, name),
    )
    db.commit()
    db.close()

    return await accept_esphome_node_async(hostname, psk=psk, name=name)


def _fan_speed_command(params):
    speed = str(params.get("speed", "")).lower()
    if speed in ("off", ""):
        return {"state": False}
    if speed in ("low", "medium", "high"):
        return {"state": True, "speed": FanSpeed[speed.upper()]}
    return {"state": True}


async def control_esphome_device_async(
    hostname,
    key,
    domain,
    command,
    params=None,
    *,
    origin="system",
    user_id=None,
    requested_command=None,
    context=None,
):
    """Send a control command to one entity (see _control_esphome_device_async), then record it
    in device_command_history (see device_commands.py) off the event loop."""
    success, message = await _control_esphome_device_async(hostname, key, domain, command, params)
    await asyncio.to_thread(
        record_device_command,
        source="esphome",
        entity_ref=f"{hostname}:{key}",
        command=command,
        params=params,
        success=success,
        message=message,
        origin=origin,
        user_id=user_id,
        requested_command=requested_command,
        context=context,
    )
    return success, message


async def _control_esphome_device_async(hostname, key, domain, command, params=None):
    """Send a control command to one entity. `domain`/`key` come from the smarthome_devices row
    (device_type, esp_entity_id's ':key' suffix) -- see routes/iot.py's unified control endpoint.
    Command vocabulary matches what ControlBlade.jsx already sends for HA/ST (turn_on/turn_off,
    set_brightness, lock/unlock, set_speed, set_position, set_temperature, media_play/pause,
    volume_set) -- no ESPHome-specific command names."""
    params = params or {}
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "SELECT ip_address, port, psk FROM esphome_nodes WHERE hostname = %s AND accepted = TRUE",
        (hostname,),
    )
    row = cursor.fetchone()
    db.close()
    if not row:
        return False, "Node not found or not accepted"

    ip_address, port, psk = row
    psk = secrets_utils.decrypt_or_plaintext(psk) if psk else psk
    host = ip_address or hostname
    client = APIClient(host, port, password=None, noise_psk=psk or None)

    try:
        await asyncio.wait_for(client.connect(login=True), timeout=10)

        if domain in ("switch", "light", "fan") and command in ("turn_on", "turn_off"):
            state = command == "turn_on"
            if domain == "switch":
                client.switch_command(key=key, state=state)
            elif domain == "light":
                client.light_command(key=key, state=state)
            else:
                client.fan_command(key=key, state=state)
        elif domain == "light" and command == "set_brightness":
            # ControlBlade's slider sends 0-100 (percent), matching HA's brightness_pct
            # convention -- not aioesphomeapi's raw 0-255 brightness field, hence /100 not /255.
            brightness = float(params.get("brightness", 100)) / 100
            client.light_command(key=key, state=True, brightness=brightness)
        elif domain == "lock" and command in ("lock", "unlock"):
            client.lock_command(
                key=key, command=LockCommand.LOCK if command == "lock" else LockCommand.UNLOCK
            )
        elif domain == "fan" and command == "set_speed":
            client.fan_command(key=key, **_fan_speed_command(params))
        elif domain == "cover" and command == "set_position":
            client.cover_command(key=key, position=float(params.get("position", 0)) / 100)
        elif domain == "climate" and command == "set_temperature":
            client.climate_command(key=key, target_temperature=float(params["temperature"]))
        elif domain == "media_player" and command in ("media_play", "media_pause"):
            mp_command = (
                MediaPlayerCommand.PLAY if command == "media_play" else MediaPlayerCommand.PAUSE
            )
            client.media_player_command(key=key, command=mp_command)
        elif domain == "media_player" and command == "volume_set":
            # Same 0-100 percent -> 0.0-1.0 normalization as brightness/position above; this was
            # previously passing ControlBlade's raw 0-100 slider value straight through.
            client.media_player_command(key=key, volume=float(params.get("volume", 0)) / 100)
        else:
            return False, f"Unsupported command '{command}' for domain '{domain}'"

        return True, "Command sent"
    except Exception as e:
        logger.error(f"Error controlling ESPHome entity {hostname}:{key}: {e}")
        return False, str(e)
    finally:
        await client.disconnect()


# --- Sync (periodic, upserts into smarthome_devices) ----------------------------------------


def _entity_last_state(domain, entity, state):
    """Serializes one entity's state into the JSON stored in smarthome_devices.last_state.

    sensor/binary_sensor are normalized into the same {"state": ..., "attributes": {...}} shape
    ha_utils.py already produces for Home Assistant entities -- ControlBlade.jsx and
    FavoriteDeviceTile.jsx read that shape directly (state.state, state.attributes.
    unit_of_measurement) and would otherwise get ESPHome's raw nested
    {"state": {"state": <value>, "key": ..., ...}} object handed straight into JSX, which
    crashes React ("Objects are not valid as a React child") the moment a sensor's ControlBlade
    is opened. Other domains keep the original raw shape for now -- ESPHome light/switch/climate
    control already works off esp_entity_id's key, not this field, so a full HA-shape
    normalization (brightness/position/etc. attributes) is out of scope here; only the domains
    that get their raw value *displayed* needed fixing.
    """
    if domain in ("sensor", "binary_sensor"):
        attributes = {}
        unit = getattr(entity, "unit_of_measurement", "") or ""
        if unit:
            attributes["unit_of_measurement"] = unit
        return {"state": state.state if state else None, "attributes": attributes}

    return {
        "object_id": entity.object_id,
        "key": entity.key,
        "state": state.to_dict() if state else None,
    }


# Domains whose readings are kept for learning. A numeric `sensor` is recorded as its value; an
# on/off domain is recorded as 1.0 / 0.0, so the same FLOAT column holds a duty cycle (the mean of a
# binary sensor, light or switch over a window is the fraction of time it was on).
_HISTORY_DOMAINS = ("sensor", "binary_sensor", "switch", "light")


def _record_sensor_history(cursor, smarthome_device_id, domain, state):
    """Best-effort append to smarthome_sensor_history (SA-9 Phase 2, extended in LF-0b) -- one row
    per reading, so the SA layer has something to learn "typical for this time of day" from.

    Numeric `sensor` readings were always kept; binary sensors, lights and switches were skipped
    ("no numeric range to learn"), which left every on/off IoT state without history. They are now
    kept as 1.0 / 0.0. A missing / non-numeric / NaN reading is skipped (a binary sensor that
    hasn't reported yet has `missing_state`). Shares the caller's connection/cursor, but a failure
    here must never break the smarthome_devices upsert it's riding along with -- same "must never
    affect the thing that already succeeded" discipline service_api._persist_household_events()
    uses.
    """
    if domain not in _HISTORY_DOMAINS or state is None:
        return
    if getattr(state, "missing_state", False) is True:
        return
    value = state.state
    if isinstance(value, bool):
        value = 1.0 if value else 0.0
    elif not isinstance(value, (int, float)) or value != value:  # not a number, or NaN
        return
    try:
        cursor.execute(
            "INSERT INTO smarthome_sensor_history (smarthome_device_id, value, recorded_at) "
            "VALUES (%s, %s, %s)",
            (smarthome_device_id, value, datetime.now(timezone.utc)),
        )
    except Exception as e:
        logger.error(f"Failed to record sensor history for device {smarthome_device_id}: {e}")


def _upsert_node_entities(hostname, device_info, entities, states):
    """Shared by accept_esphome_node_async (initial sync of one node) and
    sync_esphome_devices_async (periodic sync of all accepted nodes). Mirrors
    ha_utils.sync_ha_devices()'s per-entity upsert + MAC-based device linking."""
    db = get_connection()
    cursor = db.cursor()

    cursor.execute("SELECT id FROM environment ORDER BY id LIMIT 1")
    env_row = cursor.fetchone()
    env_id = env_row[0] if env_row else None

    device_id = None
    mac_address = (device_info.mac_address or "").upper() if device_info else None
    if mac_address:
        cursor.execute("SELECT id FROM device WHERE UPPER(MAC) = %s", (mac_address,))
        row = cursor.fetchone()
        if row:
            device_id = row[0]

    synced = 0
    for entity in entities:
        domain = _ENTITY_DOMAIN_MAP.get(type(entity).__name__)
        if domain is None:
            continue

        esp_entity_id = f"{hostname}:{entity.key}"
        name = entity.name or entity.object_id or esp_entity_id
        state = states.get(entity.key)
        online = state is not None
        last_state = jsonutil.dumps(_entity_last_state(domain, entity, state)).decode("utf-8")

        cursor.execute(
            "SELECT id FROM smarthome_devices WHERE source = 'esphome' AND esp_entity_id = %s",
            (esp_entity_id,),
        )
        existing = cursor.fetchone()

        if existing:
            cursor.execute(
                """
                UPDATE smarthome_devices
                SET name = %s,
                    mac_address = COALESCE(%s, mac_address),
                    device_type = %s,
                    online = %s,
                    last_state = %s,
                    device_id = COALESCE(device_id, %s)
                WHERE id = %s
                """,
                (name, mac_address, domain, online, last_state, device_id, existing[0]),
            )
            smarthome_device_id = existing[0]
        else:
            cursor.execute(
                """
                INSERT INTO smarthome_devices
                    (name, source, esp_entity_id, mac_address, device_type, online,
                     last_state, environment_id, device_id)
                VALUES (%s, 'esphome', %s, %s, %s, %s, %s, %s, %s)
                """,
                (name, esp_entity_id, mac_address, domain, online, last_state, env_id, device_id),
            )
            smarthome_device_id = cursor.lastrowid
        _record_sensor_history(cursor, smarthome_device_id, domain, state)
        synced += 1

    db.commit()
    db.close()
    logger.info(f"Synced {synced} entities from ESPHome node {hostname}")
    return synced


async def sync_esphome_devices_async():
    if not is_esphome_enabled():
        logger.warning("ESPHome disabled, skipping sync")
        return False

    nodes = get_esphome_nodes(accepted=True)
    if not nodes:
        logger.info("No accepted ESPHome nodes, skipping sync")
        return False

    total = 0
    for node in nodes:
        host = node["ip_address"] or node["hostname"]
        try:
            db = get_connection()
            cursor = db.cursor()
            cursor.execute("SELECT psk FROM esphome_nodes WHERE hostname = %s", (node["hostname"],))
            psk_row = cursor.fetchone()
            db.close()
            psk = psk_row[0] if psk_row else None
            psk = secrets_utils.decrypt_or_plaintext(psk) if psk else psk

            device_info, entities, states = await _fetch_node_snapshot(host, node["port"], psk)
            total += _upsert_node_entities(node["hostname"], device_info, entities, states)
        except Exception as e:
            logger.error(f"Error syncing ESPHome node {node['hostname']}: {e}")

    return total > 0


def sync_esphome_devices():
    """Sync wrapper for service_device's blocking Kafka consumer loop -- mirrors
    ha_utils.sync_ha_devices()'s call shape (see service_device/app.py's action dispatch)."""
    return asyncio.run(sync_esphome_devices_async())


# --- Push (persistent, Phase 5) --------------------------------------------------------------
#
# Replaces the connect/snapshot/disconnect cycle above with one persistent, auto-reconnecting
# Noise connection per accepted node, kept open for the life of the process and fed by
# aioesphomeapi's subscribe_states() -- real-time push instead of a 15-minute poll. See
# todo/todo_esphome.md Design section 2, Phase B. The Kafka-triggered sync_esphome_devices()
# above still runs on its existing 15-minute schedule alongside this as a reconciliation
# fallback (picks up entities added to a node since its last connect, and self-heals if a push
# connection silently wedges) -- it is not removed, just no longer the primary state source for
# already-accepted nodes.

_NODE_POLL_INTERVAL = 30  # seconds between re-checking which nodes are accepted


def _handle_state_push(hostname, entity_map, state):
    """subscribe_states() callback for one node's persistent connection -- upserts just the one
    changed entity's last_state, unlike _upsert_node_entities' full-node resync. Runs
    synchronously (not scheduled as a task) since the DB call is a quick blocking round-trip and
    this whole loop already lives on its own dedicated thread -- consistent with every other DB
    call in this module."""
    entity = entity_map.get(state.key)
    if entity is None:
        return
    esp_entity_id = f"{hostname}:{state.key}"
    domain = _ENTITY_DOMAIN_MAP.get(type(entity).__name__)
    last_state = jsonutil.dumps(_entity_last_state(domain, entity, state)).decode("utf-8")
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "SELECT id FROM smarthome_devices WHERE source = 'esphome' AND esp_entity_id = %s",
        (esp_entity_id,),
    )
    row = cursor.fetchone()
    cursor.execute(
        "UPDATE smarthome_devices SET online = TRUE, last_state = %s "
        "WHERE source = 'esphome' AND esp_entity_id = %s",
        (last_state, esp_entity_id),
    )
    if row:
        _record_sensor_history(cursor, row[0], domain, state)
    db.commit()
    db.close()


def _mark_node_entities_offline(hostname):
    db = get_connection()
    cursor = db.cursor()
    cursor.execute(
        "UPDATE smarthome_devices SET online = FALSE "
        "WHERE source = 'esphome' AND esp_entity_id LIKE %s",
        (f"{hostname}:%",),
    )
    db.commit()
    db.close()


async def _run_node_push_connection(hostname, ip_address, port, psk, stop_event):
    """One persistent connection for one accepted node, using aioesphomeapi's ReconnectLogic for
    automatic reconnect/backoff -- the same helper Home Assistant core itself uses for this exact
    purpose, rather than hand-rolling reconnect logic here. Runs until stop_event is set (checked
    every second) or the node is dropped from the accepted list by run_push_state_loop, which
    cancels this task directly."""
    host = ip_address or hostname
    client = APIClient(host, port, password=None, noise_psk=psk or None)
    entity_map = {}

    def on_state(state):
        _handle_state_push(hostname, entity_map, state)

    async def on_connect():
        device_info = await client.device_info()
        entities, _services = await client.list_entities_services()
        entity_map.clear()
        entity_map.update({entity.key: entity for entity in entities})
        _upsert_node_entities(hostname, device_info, entities, {})
        client.subscribe_states(on_state)
        logger.info(
            f"ESPHome push connection established for {hostname} ({len(entities)} entities)"
        )

    async def on_disconnect(expected_disconnect):
        _mark_node_entities_offline(hostname)
        if not expected_disconnect:
            logger.warning(f"ESPHome push connection to {hostname} dropped, reconnecting")

    logic = ReconnectLogic(
        client=client, on_connect=on_connect, on_disconnect=on_disconnect, name=hostname
    )
    await logic.start()
    try:
        while not stop_event.is_set():
            await asyncio.sleep(1)
    finally:
        await logic.stop()
        try:
            await client.disconnect()
        except Exception as e:
            logger.warning(f"Error disconnecting ESPHome push connection for {hostname}: {e}")


def _get_node_psk(hostname):
    db = get_connection()
    cursor = db.cursor()
    cursor.execute("SELECT psk FROM esphome_nodes WHERE hostname = %s", (hostname,))
    row = cursor.fetchone()
    db.close()
    psk = row[0] if row else None
    return secrets_utils.decrypt_or_plaintext(psk) if psk else psk


async def run_push_state_loop(stop_event):
    """Top-level entry point for the push-state loop: keeps one persistent connection task
    running per currently-accepted node, starting new ones and cancelling removed ones every
    _NODE_POLL_INTERVAL seconds so a node accepted (or removed) via the API is picked up without
    a service restart. Exits once stop_event is set, cancelling every in-flight connection task
    first. No-ops immediately if ESPHome is disabled -- matches sync_esphome_devices_async's own
    is_esphome_enabled() check."""
    if not is_esphome_enabled():
        logger.info("ESPHome disabled, push-state loop not starting")
        return

    tasks = {}
    while not stop_event.is_set():
        accepted_hostnames = {node["hostname"]: node for node in get_esphome_nodes(accepted=True)}

        for hostname in [h for h in tasks if h not in accepted_hostnames]:
            tasks.pop(hostname).cancel()

        for hostname, node in accepted_hostnames.items():
            if hostname in tasks and not tasks[hostname].done():
                continue
            psk = _get_node_psk(hostname)
            tasks[hostname] = asyncio.create_task(
                _run_node_push_connection(
                    hostname, node["ip_address"], node["port"], psk, stop_event
                )
            )

        await asyncio.sleep(_NODE_POLL_INTERVAL)

    for task in tasks.values():
        task.cancel()
    await asyncio.gather(*tasks.values(), return_exceptions=True)


def start_push_state_thread(stop_event):
    """Synchronous entry point service_device's main thread calls once at startup. Runs
    run_push_state_loop() on its own dedicated background thread with its own long-lived asyncio
    event loop (daemon=True so it never blocks process exit on its own) -- see the module
    docstring's "third calling convention" note for why this needs a different shape than every
    other function here."""

    def _run():
        asyncio.run(run_push_state_loop(stop_event))

    thread = threading.Thread(target=_run, name="esphome-push-state", daemon=True)
    thread.start()
    return thread
