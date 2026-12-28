"""IoT integration routes (Home Assistant + SmartThings + ESPHome)."""

import asyncio
import logging
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from common import jsonutil  # noqa: E402
import pymysql

from dependencies import db_connection, get_producer, manager
from models import (
    HAControl,
    HAConfig,
    STControl,
    STConfig,
    IoTProvider,
    LinkDevice,
    IOTDeviceControl,
    FavoriteDevice,
    ESPHomeAccept,
    ESPHomeControl,
    ESPHomeConfig,
    ESPHomeManualAdd,
)
from auth.dependencies import CurrentUser, require_auth, require_permission

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["iot"])

MAX_FAVORITE_DEVICES = 10

# Generic IoT commands collapse onto four structured verbs for the durable household
# event log (SA-12 Phase 0b follow-up). Anything that is not an explicit on/off/toggle --
# brightness, temperature, mode, position, lock/unlock, media, volume, ... -- is recorded
# as a "set".
_DEVICE_COMMAND_VERB = {
    "turn_on": "turned_on",
    "turn_off": "turned_off",
    "toggle": "toggled",
}


def _emit_device_event(device_id, device_type, command, message):
    """Record a *successful* IoT control action as a structured household event.

    Reuses the same event-stream -> service_api._persist_household_events() path every other
    structured producer uses (SA-11); best-effort, a failure here must never affect the
    control response the caller already succeeded at.
    """
    try:
        producer = get_producer()
        if not producer:
            return
        verb = _DEVICE_COMMAND_VERB.get(command, "set")
        now = datetime.now(timezone.utc)
        producer.send(
            "event-stream",
            {
                "id": f"device_{verb}_{device_id}_{now.strftime('%Y%m%d%H%M%S%f')}",
                "type": "iot",
                "message": message or f"{device_type or 'device'} {device_id}: {command}",
                "time": now.isoformat(),
                "service": "api",
                "subject_type": "device",
                "subject_id": str(device_id),
                "verb": verb,
            },
        )
        producer.flush()
    except Exception as e:  # noqa: BLE001 -- telemetry must not break device control
        logger.error(f"Failed to emit device household event: {e}")


def fetch_iot_devices_data(linked_only=False):
    """Returns devices from every configured/synced source (HA, SmartThings, ESPHome) --
    not filtered by the `iot_provider` config value. That value now only selects the *default*
    provider for actions that need a single one (see set_iot_provider below); it used to also
    gate which sources this endpoint returned at all, which meant HA and SmartThings could never
    both appear, and would have hidden ESPHome devices entirely. ESPHome runs as an always-on
    parallel source by design -- see todo/todo_esphome.md Design section 5."""
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                """
                SELECT sd.id, sd.name, sd.source, sd.ha_entity_id, sd.st_device_id,
                       sd.esp_entity_id, sd.device_type, sd.room, sd.capabilities, sd.online,
                       sd.last_state, sd.mac_address, sd.device_id as linked_device_id,
                       d.IP, d.position_x, d.position_y, dt.type as linked_device_type
                FROM smarthome_devices sd
                JOIN (
                    SELECT MAX(id) AS id
                    FROM smarthome_devices
                    GROUP BY source, COALESCE(ha_entity_id, st_device_id, esp_entity_id)
                ) latest ON latest.id = sd.id
                LEFT JOIN device d ON sd.device_id = d.id
                LEFT JOIN device_types dt ON d.device_type = dt.id
                WHERE (%s = FALSE OR sd.device_id IS NOT NULL)
            """,
                (1 if linked_only else 0,),
            )

            devices = []
            for row in cursor.fetchall():
                linked_device_id = row[12]
                devices.append(
                    {
                        "id": row[0],
                        "name": row[1],
                        "source": row[2],
                        "ha_entity_id": row[3],
                        "st_device_id": row[4],
                        "esp_entity_id": row[5],
                        "device_type": row[6],
                        "room": row[7],
                        "capabilities": jsonutil.loads(row[8]) if row[8] else [],
                        "online": bool(row[9]),
                        "last_state": jsonutil.loads(row[10]) if row[10] else {},
                        "mac_address": row[11],
                        "linked": linked_device_id is not None,
                        "local_device": (
                            {
                                "id": linked_device_id,
                                "IP": row[13],
                                "position_x": row[14],
                                "position_y": row[15],
                                "device_type": row[16],
                            }
                            if linked_device_id
                            else None
                        ),
                    }
                )
            return devices
    except pymysql.Error as e:
        logger.error(f"Error fetching IoT devices data: {str(e)}")
        return []


def fetch_favorite_devices(user_id):
    """A user's favorited IoT devices, in position order, in the same shape
    fetch_iot_devices_data() returns (source/last_state included) so the Nexus quick-controls
    pane can render them without a second lookup."""
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT smarthome_device_id FROM device_favorites "
                "WHERE user_id = %s ORDER BY position ASC",
                (user_id,),
            )
            favorite_ids = [row[0] for row in cursor.fetchall()]
    except pymysql.Error as e:
        logger.error(f"Error fetching favorite device ids: {str(e)}")
        return []

    if not favorite_ids:
        return []

    devices_by_id = {d["id"]: d for d in fetch_iot_devices_data()}
    return [devices_by_id[i] for i in favorite_ids if i in devices_by_id]


async def broadcast_iot_devices():
    while True:
        try:
            devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
            await manager.broadcast("iot_devices", devices)
        except Exception as e:
            logger.error(f"Error broadcasting IoT devices: {str(e)}")
        await asyncio.sleep(30)


# --- Home Assistant ---


@router.get("/iot/ha/status")
async def get_ha_status():
    try:
        from common import ha_utils

        connected, message = ha_utils.test_ha_connection()
        return {"connected": connected, "message": message}
    except Exception as e:
        logger.error(f"Error checking HA status: {str(e)}")
        return {"connected": False, "error": "Failed to check status"}


@router.get("/iot/ha/devices")
async def get_ha_devices():
    try:
        from common import ha_utils

        devices = ha_utils.get_ha_devices()
        return devices
    except Exception as e:
        logger.error(f"Error fetching HA devices: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/ha/devices/{entity_id}/control")
async def control_ha_device(
    entity_id: str, data: HAControl, _perm=Depends(require_permission("iot", "control"))
):
    service_map = {
        "turn_on": "turn_on",
        "turn_off": "turn_off",
        "toggle": "toggle",
        "set_brightness": "turn_on",
    }
    service = service_map.get(data.command, data.command)

    try:
        from common import ha_utils

        success, message = ha_utils.ha_control_device(
            entity_id,
            service,
            data.params,
            origin="user",
            user_id=_perm.id,
            requested_command=data.command,
            context={"endpoint": "ha_control"},
        )
        if success:
            # Same stale-state problem as control_iot_device: persist the new state before
            # clients re-read smarthome_devices (otherwise it's the pre-command value for up to
            # 15 min), then push the fresh list to connected clients.
            await asyncio.get_event_loop().run_in_executor(
                None, ha_utils.refresh_ha_device_state, entity_id, data.command
            )
            devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
            await manager.broadcast("iot_devices", devices)
            return {"message": message, "entity_id": entity_id, "command": data.command}
        else:
            raise HTTPException(status_code=500, detail=message)
    except Exception as e:
        logger.error(f"Error controlling HA device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/iot/ha/config")
async def save_ha_config(data: HAConfig, _perm=Depends(require_permission("iot", "ha_config"))):
    try:
        from common import ha_utils

        ha_utils.save_ha_config(data.ha_url, data.ha_token)
        return {"message": "Configuration saved"}
    except Exception as e:
        logger.error(f"Error saving HA config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/ha/sync")
async def trigger_ha_sync(_perm=Depends(require_permission("iot", "ha_sync"))):
    try:
        producer = get_producer()
        if producer:
            producer.send("device", {"action": "iot_ha_sync"})
            producer.flush()
            logger.info("HA sync triggered")
            return {"message": "Sync triggered"}
        else:
            raise HTTPException(status_code=500, detail="Failed to connect to Kafka")
    except Exception as e:
        logger.error(f"Error triggering HA sync: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# --- SmartThings ---


@router.get("/iot/st/status")
async def get_st_status():
    try:
        from common import st_utils

        connected, message = st_utils.test_st_connection()
        return {"connected": connected, "message": message}
    except Exception as e:
        logger.error(f"Error checking ST status: {str(e)}")
        return {"connected": False, "error": "Failed to check status"}


@router.get("/iot/st/devices")
async def get_st_devices():
    try:
        from common import st_utils

        devices = st_utils.get_st_devices()
        return devices
    except Exception as e:
        logger.error(f"Error fetching ST devices: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/st/devices/{device_id}/control")
async def control_st_device(
    device_id: str, data: STControl, _perm=Depends(require_permission("iot", "control"))
):
    try:
        from common import st_utils

        success, message = st_utils.st_control_device(
            device_id,
            data.capability,
            data.command,
            data.args,
            origin="user",
            user_id=_perm.id,
            context={"endpoint": "st_control"},
        )
        if success:
            return {"message": message, "device_id": device_id, "command": data.command}
        else:
            raise HTTPException(status_code=500, detail=message)
    except Exception as e:
        logger.error(f"Error controlling ST device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/iot/st/config")
async def save_st_config(data: STConfig, _perm=Depends(require_permission("iot", "st_config"))):
    try:
        from common import st_utils

        st_utils.save_st_config(data.st_pat)
        return {"message": "Configuration saved"}
    except Exception as e:
        logger.error(f"Error saving ST config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/st/sync")
async def trigger_st_sync(_perm=Depends(require_permission("iot", "st_sync"))):
    try:
        producer = get_producer()
        if producer:
            producer.send("device", {"action": "iot_st_sync"})
            producer.flush()
            logger.info("ST sync triggered")
            return {"message": "Sync triggered"}
        else:
            raise HTTPException(status_code=500, detail="Failed to connect to Kafka")
    except Exception as e:
        logger.error(f"Error triggering ST sync: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# --- ESPHome ---
# Unlike HA/ST, ESPHome has no single URL/token to configure -- each node is discovered over
# mDNS and accepted individually (see todo/todo_esphome.md Design section 1 for why discovered
# nodes require an explicit accept step rather than auto-linking like HA/ST sync does).


@router.get("/iot/esphome/status")
async def get_esphome_status():
    try:
        from common import esphome_utils

        enabled = esphome_utils.is_esphome_enabled()
        accepted = esphome_utils.get_esphome_nodes(accepted=True)
        return {"enabled": enabled, "accepted_nodes": len(accepted), "nodes": accepted}
    except Exception as e:
        logger.error(f"Error checking ESPHome status: {str(e)}")
        return {"enabled": False, "error": "Failed to check status"}


@router.put("/iot/esphome/config")
async def save_esphome_config(
    data: ESPHomeConfig, _perm=Depends(require_permission("iot", "esphome_config"))
):
    try:
        from common import esphome_utils

        esphome_utils.save_esphome_enabled(data.enabled)
        return {"message": "Configuration saved"}
    except Exception as e:
        logger.error(f"Error saving ESPHome config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/iot/esphome/nodes")
async def get_esphome_nodes(accepted: bool | None = None):
    try:
        from common import esphome_utils

        return esphome_utils.get_esphome_nodes(accepted=accepted)
    except Exception as e:
        logger.error(f"Error fetching ESPHome nodes: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


_ESPHOME_DISCOVERY_WAIT_SECONDS = 10  # discover_esphome_nodes()'s 8s zeroconf timeout + buffer


@router.post("/iot/esphome/discover")
async def trigger_esphome_discovery(
    _perm=Depends(require_permission("iot", "esphome_discover")),
):
    """Dispatches the mDNS scan to service_device via Kafka rather than running it here --
    service_api is on the bridge network (alfr3d_default) and can't see LAN multicast traffic at
    all, but service_device can (host network mode, the same reason it handles arp-scan). This
    previously called esphome_utils.discover_esphome_nodes() directly in a worker thread, which
    silently found nothing on a real LAN since the scan never left this container's network
    namespace. Waits _ESPHOME_DISCOVERY_WAIT_SECONDS (matching the scan's own ~8s zeroconf
    timeout) before reading esphome_nodes back, so the HTTP response stays synchronous and
    Integrations.jsx's existing await-then-refresh flow needs no changes."""
    try:
        from common import esphome_utils

        producer = get_producer()
        if not producer:
            raise HTTPException(status_code=500, detail="Failed to connect to Kafka")
        producer.send("device", {"action": "iot_esphome_discover"})
        producer.flush()

        await asyncio.sleep(_ESPHOME_DISCOVERY_WAIT_SECONDS)
        nodes = await asyncio.get_event_loop().run_in_executor(
            None, esphome_utils.get_esphome_nodes
        )
        return {"message": f"Discovery scan complete ({len(nodes)} known node(s))", "nodes": nodes}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error running ESPHome discovery: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/esphome/nodes/manual")
async def add_esphome_node_manual(
    data: ESPHomeManualAdd,
    _perm=Depends(require_permission("iot", "esphome_accept")),
):
    """Fallback for when mDNS discovery can't reach a node (client isolation on the Wi-Fi, a
    VLAN, an AP that blocks multicast) -- lets a known IP be onboarded directly instead of
    depending on the /discover scan finding it first."""
    try:
        from common import esphome_utils

        success, message, _device_info = await esphome_utils.add_esphome_node_manual_async(
            data.ip_address, data.port, psk=data.psk, name=data.name
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)

        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        return {"message": message}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding ESPHome node manually at {data.ip_address}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/esphome/nodes/{hostname}/accept")
async def accept_esphome_node(
    hostname: str,
    data: ESPHomeAccept,
    _perm=Depends(require_permission("iot", "esphome_accept")),
):
    try:
        from common import esphome_utils

        success, message, _device_info = await esphome_utils.accept_esphome_node_async(
            hostname, psk=data.psk, name=data.name
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)

        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        return {"message": message, "hostname": hostname}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error accepting ESPHome node {hostname}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/iot/esphome/nodes/{hostname}")
async def remove_esphome_node(
    hostname: str, _perm=Depends(require_permission("iot", "esphome_remove"))
):
    try:
        from common import esphome_utils

        esphome_utils.remove_esphome_node(hostname)
        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        return {"message": "Node removed", "hostname": hostname}
    except Exception as e:
        logger.error(f"Error removing ESPHome node {hostname}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/esphome/entities/{hostname}/{key}/control")
async def control_esphome_entity(
    hostname: str,
    key: int,
    data: ESPHomeControl,
    _perm=Depends(require_permission("iot", "control")),
):
    try:
        from common import esphome_utils

        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT device_type FROM smarthome_devices WHERE source = 'esphome' "
                "AND esp_entity_id = %s",
                (f"{hostname}:{key}",),
            )
            row = cursor.fetchone()
        domain = row[0] if row else None
        if not domain:
            raise HTTPException(status_code=404, detail="Entity not found")

        success, message = await esphome_utils.control_esphome_device_async(
            hostname,
            key,
            domain,
            data.command,
            data.params,
            origin="user",
            user_id=_perm.id,
            context={"endpoint": "esphome_control"},
        )
        if not success:
            raise HTTPException(status_code=500, detail=message)

        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        return {"message": message, "hostname": hostname, "key": key, "command": data.command}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error controlling ESPHome entity {hostname}:{key}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/esphome/sync")
async def trigger_esphome_sync(_perm=Depends(require_permission("iot", "esphome_sync"))):
    try:
        producer = get_producer()
        if producer:
            producer.send("device", {"action": "iot_esphome_sync"})
            producer.flush()
            logger.info("ESPHome sync triggered")
            return {"message": "Sync triggered"}
        else:
            raise HTTPException(status_code=500, detail="Failed to connect to Kafka")
    except Exception as e:
        logger.error(f"Error triggering ESPHome sync: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# --- Unified IoT ---


@router.get("/iot/status")
async def get_iot_status():
    try:
        from common import ha_utils, st_utils, esphome_utils

        ha_connected, ha_message = ha_utils.test_ha_connection()
        st_connected, st_message = st_utils.test_st_connection()
        esphome_enabled = esphome_utils.is_esphome_enabled()
        esphome_nodes = esphome_utils.get_esphome_nodes(accepted=True)
        esphome_message = (
            f"{len(esphome_nodes)} node(s) accepted" if esphome_enabled else "Disabled"
        )
        return {
            "ha": {"connected": ha_connected, "message": ha_message},
            "st": {"connected": st_connected, "message": st_message},
            "esphome": {
                "connected": esphome_enabled and len(esphome_nodes) > 0,
                "message": esphome_message,
            },
        }
    except Exception as e:
        logger.error(f"Error checking IoT status: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to check IoT status")


@router.get("/iot/devices")
async def get_iot_devices(linked: bool = False):
    try:
        devices = await asyncio.get_event_loop().run_in_executor(
            None, fetch_iot_devices_data, linked
        )
        return devices
    except Exception as e:
        logger.error(f"Error fetching IoT devices: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


async def _resolve_live_ha_entity(device_id: int, ha_entity_id: str) -> str:
    """The HA entity a control command should actually hit.

    HA's service API answers 200 for an entity that no longer exists, so a stored entity_id that
    HA has renamed or removed made every command "succeed" while doing nothing. If HA no longer
    has the entity, re-run the sync now -- it re-points a renamed row (matched by MAC / HA device
    id) or prunes a removed one -- and use the row's current entity_id; 404 if it is gone."""
    from common import ha_utils

    loop = asyncio.get_event_loop()
    exists = await loop.run_in_executor(None, ha_utils.ha_entity_exists, ha_entity_id)
    if exists is not False:  # True, or None when HA is unreachable (let the command report it)
        return ha_entity_id

    await loop.run_in_executor(None, ha_utils.sync_ha_devices)
    devices = await loop.run_in_executor(None, fetch_iot_devices_data)
    await manager.broadcast("iot_devices", devices)
    current = next((d for d in devices if d["id"] == device_id), None)
    if current and current.get("ha_entity_id") and current["ha_entity_id"] != ha_entity_id:
        return current["ha_entity_id"]
    raise HTTPException(
        status_code=404,
        detail="This device no longer exists in Home Assistant and has been removed.",
    )


@router.post("/iot/devices/{device_id}/control")
async def control_iot_device(
    device_id: int, data: IOTDeviceControl, _perm=Depends(require_permission("iot", "control"))
):
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT source, ha_entity_id, device_type, esp_entity_id, st_device_id "
                "FROM smarthome_devices WHERE id = %s",
                (device_id,),
            )
            row = cursor.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail="Device not found")

        source, ha_entity_id, device_type, esp_entity_id, st_device_id = (
            row[0],
            row[1],
            row[2],
            row[3],
            row[4],
        )
        command = data.command
        _command_context = {"endpoint": "device_control", "device_id": device_id}

        if source == "homeassistant" and ha_entity_id:
            from common import ha_utils

            ha_entity_id = await _resolve_live_ha_entity(device_id, ha_entity_id)

            if command == "turn_on":
                service = "turn_on"
            elif command == "turn_off":
                service = "turn_off"
            elif command == "toggle":
                service = "toggle"
            elif command == "set_brightness":
                service = "turn_on"
            elif command == "set_temperature":
                service = "set_temperature"
            elif command == "set_mode":
                service = "set_mode"
            elif command == "lock":
                service = "lock"
            elif command == "unlock":
                service = "unlock"
            elif command == "set_speed":
                service = "set_percentage"
            elif command == "set_position":
                service = "set_cover_position"
            elif command == "media_play":
                service = "media_play"
            elif command == "media_pause":
                service = "media_pause"
            elif command == "volume_set":
                service = "volume_set"
            else:
                service = command

            params = ha_utils.translate_generic_control_params(command, data.params)
            success, message = ha_utils.ha_control_device(
                ha_entity_id,
                service,
                params,
                origin="user",
                user_id=_perm.id,
                requested_command=command,
                context=_command_context,
            )
            if success:
                _emit_device_event(device_id, device_type, command, message)
                # Persist the entity's new state first: smarthome_devices is otherwise only
                # refreshed every 15 min, so the fetch below would hand clients the stale
                # pre-command state (the Deck then re-sent the same command).
                await asyncio.get_event_loop().run_in_executor(
                    None, ha_utils.refresh_ha_device_state, ha_entity_id, command
                )
                devices = await asyncio.get_event_loop().run_in_executor(
                    None, fetch_iot_devices_data
                )
                await manager.broadcast("iot_devices", devices)
                return {
                    "message": message,
                    "device_id": device_id,
                    "command": command,
                    "device_type": device_type,
                }
            else:
                raise HTTPException(status_code=500, detail=message)
        elif source == "esphome" and esp_entity_id:
            from common import esphome_utils

            hostname, _, key = esp_entity_id.rpartition(":")
            success, message = await esphome_utils.control_esphome_device_async(
                hostname,
                int(key),
                device_type,
                command,
                data.params or {},
                origin="user",
                user_id=_perm.id,
                context=_command_context,
            )
            if success:
                _emit_device_event(device_id, device_type, command, message)
                devices = await asyncio.get_event_loop().run_in_executor(
                    None, fetch_iot_devices_data
                )
                await manager.broadcast("iot_devices", devices)
                return {
                    "message": message,
                    "device_id": device_id,
                    "command": command,
                    "device_type": device_type,
                }
            else:
                raise HTTPException(status_code=500, detail=message)
        elif source == "smartthings" and st_device_id:
            from common import st_utils

            mapped = st_utils.translate_generic_control_params(device_type, command, data.params)
            if mapped is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"Unsupported command '{command}' for device type '{device_type}'",
                )
            capability, st_command, args = mapped
            success, message = st_utils.st_control_device(
                st_device_id,
                capability,
                st_command,
                args,
                origin="user",
                user_id=_perm.id,
                requested_command=command,
                context=_command_context,
            )
            if success:
                _emit_device_event(device_id, device_type, command, message)
                devices = await asyncio.get_event_loop().run_in_executor(
                    None, fetch_iot_devices_data
                )
                await manager.broadcast("iot_devices", devices)
                return {
                    "message": message,
                    "device_id": device_id,
                    "command": command,
                    "device_type": device_type,
                }
            else:
                raise HTTPException(status_code=500, detail=message)
        else:
            raise HTTPException(status_code=400, detail="Unsupported source or device")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error controlling IoT device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/iot/devices/{device_id}")
async def remove_iot_device(device_id: int, _perm=Depends(require_permission("iot", "remove"))):
    """Delete a synced smarthome device row for good. sync_ha_devices()/sync_st_devices()
    only ever insert/update, so a device that is genuinely gone -- left behind in a house
    move, an integration removed -- otherwise lingers forever. Sync is deliberately NOT
    auto-pruning (a device that drops off for a day mid-recovery must not be destroyed);
    removal is an explicit, technoking-only action instead.

    device_favorites cascades on its own. household_events history is keyed by a loose
    subject_id (not an FK) and is left intact. (device_command_history, whose FK used to need
    clearing first, was dropped by migration 043 -- it never had a writer.)"""
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "SELECT id, name, source FROM smarthome_devices WHERE id = %s", (device_id,)
            )
            row = cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Device not found")

            cursor.execute("DELETE FROM smarthome_devices WHERE id = %s", (device_id,))
            db.commit()

        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        return {"message": "Device removed", "device_id": device_id, "name": row[1]}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error removing IoT device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/iot/favorites")
async def get_favorite_devices(user: CurrentUser = Depends(require_auth)):
    try:
        favorites = await asyncio.get_event_loop().run_in_executor(
            None, fetch_favorite_devices, user.id
        )
        return favorites
    except Exception as e:
        logger.error(f"Error fetching favorite devices: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/iot/favorites")
async def add_favorite_device(data: FavoriteDevice, user: CurrentUser = Depends(require_auth)):
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute("SELECT id FROM smarthome_devices WHERE id = %s", (data.device_id,))
            if not cursor.fetchone():
                raise HTTPException(status_code=404, detail="Device not found")

            cursor.execute(
                "SELECT id FROM device_favorites WHERE user_id = %s AND smarthome_device_id = %s",
                (user.id, data.device_id),
            )
            already_favorited = cursor.fetchone() is not None

            if not already_favorited:
                cursor.execute(
                    "SELECT COUNT(*) FROM device_favorites WHERE user_id = %s", (user.id,)
                )
                if cursor.fetchone()[0] >= MAX_FAVORITE_DEVICES:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Maximum of {MAX_FAVORITE_DEVICES} favorite devices reached",
                    )

                cursor.execute(
                    "SELECT COALESCE(MAX(position), -1) + 1 FROM device_favorites "
                    "WHERE user_id = %s",
                    (user.id,),
                )
                next_position = cursor.fetchone()[0]
                cursor.execute(
                    "INSERT INTO device_favorites (user_id, smarthome_device_id, position) "
                    "VALUES (%s, %s, %s)",
                    (user.id, data.device_id, next_position),
                )
                db.commit()

        favorites = await asyncio.get_event_loop().run_in_executor(
            None, fetch_favorite_devices, user.id
        )
        return favorites
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error adding favorite device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/iot/favorites/{device_id}")
async def remove_favorite_device(device_id: int, user: CurrentUser = Depends(require_auth)):
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "DELETE FROM device_favorites WHERE user_id = %s AND smarthome_device_id = %s",
                (user.id, device_id),
            )
            db.commit()

        favorites = await asyncio.get_event_loop().run_in_executor(
            None, fetch_favorite_devices, user.id
        )
        return favorites
    except Exception as e:
        logger.error(f"Error removing favorite device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/iot/devices/{device_id}/link")
async def link_iot_device(
    device_id: int, data: LinkDevice, _perm=Depends(require_permission("iot", "link"))
):
    try:
        with db_connection() as db:
            cursor = db.cursor()

            cursor.execute("SELECT id, name FROM smarthome_devices WHERE id = %s", (device_id,))
            row = cursor.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="IoT device not found")

            if data.device_id is None:
                cursor.execute(
                    "UPDATE smarthome_devices SET device_id = NULL WHERE id = %s",
                    (device_id,),
                )
                db.commit()
                unlinked = True
            else:
                cursor.execute("SELECT id, name FROM device WHERE id = %s", (data.device_id,))
                target_row = cursor.fetchone()
                if not target_row:
                    raise HTTPException(status_code=404, detail="Target device not found")

                cursor.execute(
                    "UPDATE smarthome_devices SET device_id = %s WHERE id = %s",
                    (data.device_id, device_id),
                )
                db.commit()
                unlinked = False

        devices = await asyncio.get_event_loop().run_in_executor(None, fetch_iot_devices_data)
        await manager.broadcast("iot_devices", devices)
        if unlinked:
            return {"message": "Device unlinked", "device_id": device_id}
        return {
            "message": "Device linked",
            "device_id": device_id,
            "linked_to": data.device_id,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error linking IoT device: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/iot/providers")
async def get_iot_providers():
    """HA/SmartThings are listed here because `iot_provider` (below) picks a single default
    between them. ESPHome isn't -- it runs always-on in parallel regardless of that selection
    (todo/todo_esphome.md Design section 5), so it's surfaced via /iot/esphome/status instead."""
    return [
        {"id": "homeassistant", "name": "Home Assistant", "status": "configured"},
        {"id": "smartthings", "name": "SmartThings", "status": "not_configured"},
    ]


@router.put("/iot/provider")
async def set_iot_provider(
    data: IoTProvider, _perm=Depends(require_permission("iot", "set_provider"))
):
    if data.provider not in ["homeassistant", "smartthings"]:
        raise HTTPException(status_code=400, detail="Invalid provider")

    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute(
                "UPDATE config SET value = %s WHERE name = 'iot_provider'", (data.provider,)
            )
            db.commit()
        return {"message": f"Provider set to {data.provider}"}
    except Exception as e:
        logger.error(f"Error setting IoT provider: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
