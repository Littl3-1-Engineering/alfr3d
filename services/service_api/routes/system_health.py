"""The health map: one read of the machine, its containers, the cloud services Alfr3d relies on,
and the devices in the home (GET /api/system/health-map).

Owner only. It describes the host closely enough to help someone attack it (kernel, missing
security updates, what is down), so unlike other reads any signed-in role is not enough, and it is
polled rather than broadcast on /ws, which reaches every signed-in client.

Two rules hold throughout:
- Say what was observed. A value nobody could read is None or "unknown", never assumed healthy.
- Contact a cloud service only while someone has the map open, only if it is set up, and only at
  hosts Alfr3d already talks to. These checks never send household data.
"""

import asyncio
import logging
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

import host_metrics
from auth.dependencies import require_permission
from common import db_connection, ha_utils, spotify_utils, st_utils, tls_health
from dependencies import (
    _fetch_llm_config,
    _get_cached_or_fetch,
    is_docker_available,
    read_version,
    run_docker_command,
)
from routes.containers import latest_container_details
from routes.health import _learner_fit_health
from routes.system import (
    _UPDATE_CHECK_CACHE_KEY,
    _UPDATE_CHECK_TTL,
    _fetch_latest_release,
)

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["system"])

GIB = 1024**3
HOUR = 3600

# Same lines as the disk_health and backup_health cards (service_sa/sa/disk.py), so the map and a
# card never disagree. tests/test_system_health.py fails if they drift apart.
WARN_FREE_FRACTION, WARN_FREE_BYTES = 0.20, 15 * GIB
CRIT_FREE_FRACTION, CRIT_FREE_BYTES = 0.10, 7 * GIB
BACKUP_WARN_SECONDS, BACKUP_CRITICAL_SECONDS = 36 * HOUR, 96 * HOUR
SNAPSHOT_MAX_AGE = 12 * HOUR

CPU_WARN_PERCENT = 90
CPU_WARN_SAMPLES = 30  # five minutes: a short burst is the machine doing its job
MEMORY_WARN_FRACTION, MEMORY_CRIT_FRACTION = 0.10, 0.05
# Mini PC processors slow themselves down at about 100-105 C.
TEMP_WARN, TEMP_CRIT = 85, 95
RESTART_LOOP_COUNT, RESTART_LOOP_UPTIME = 3, HOUR

OUTSIDE_TTL = 60
TCP_TIMEOUT = 4

SEVERITY = {"info": 0, "warn": 1, "critical": 2}


async def sample_host():
    """Background task: one host sample every SAMPLE_SECONDS, so the map opens with a history."""
    while True:
        try:
            await asyncio.to_thread(host_metrics.sampler.sample)
        except Exception as e:
            logger.error(f"Host sampling failed: {e}")
        await asyncio.sleep(host_metrics.SAMPLE_SECONDS)


def _iso(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        value = datetime.fromtimestamp(value, timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


# --- Cloud ---------------------------------------------------------------------------------


def _reach(host):
    """Milliseconds to open a connection to host:443, or None if it can't be reached."""
    start = time.monotonic()
    try:
        with socket.create_connection((host, 443), timeout=TCP_TIMEOUT):
            return round((time.monotonic() - start) * 1000)
    except OSError:
        return None


def _query(sql, args=()):
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute(sql, args)
        return cursor.fetchone()


def _age_seconds(naive_utc):
    return (datetime.now(timezone.utc) - naive_utc.replace(tzinfo=timezone.utc)).total_seconds()


# Each check returns (status, message): "ok", "error" (set up but not working) or "off" (not set
# up). It runs only for its own service; reachability is measured separately.


def _check_google():
    row = _query(
        "SELECT refresh_token, expires_at FROM integrations_tokens "
        "WHERE integration_type = 'google'"
    )
    if not row:
        return "off", "Not connected"
    if not row[0]:
        return "error", "Google needs you to sign in again."
    # Calendar sync runs every 15 minutes and renews an expired hour-long pass, so a pass that
    # expired hours ago means renewing it keeps failing.
    if row[1] and _age_seconds(row[1]) > 2 * HOUR:
        return "error", "The Google sign-in stopped renewing. Sign in again to restore it."
    return "ok", "Signed in"


def _check_weather():
    row = _query("SELECT value FROM config WHERE name = 'openWeather'")
    if not row or not row[0]:
        return "off", "No API key"
    row = _query(
        "SELECT forecast_updated_at FROM environment WHERE name = %s",
        (os.environ.get("ALFR3D_ENV_NAME"),),
    )
    if not row or not row[0]:
        return "ok", "Key saved, no forecast received yet"
    age = _age_seconds(row[0])  # fetched hourly
    if age > 3 * HOUR:
        return "error", f"No new forecast for {round(age / HOUR)} hours."
    return "ok", "Forecast is current"


def _check_spotify():
    if not spotify_utils.is_spotify_configured():
        return "off", "Not connected"
    if not spotify_utils.is_authorized():
        return "error", "Spotify needs you to sign in again."
    return "ok", "Signed in"


def _check_smartthings():
    if not st_utils.is_st_configured():
        return "off", "Not connected"
    connected, message = st_utils.test_st_connection()
    if connected:
        return "ok", "Answering"
    if message in ("HTTP 401", "HTTP 403"):
        return "error", "SmartThings rejected the access token. Tokens expire; add a new one."
    return "error", f"SmartThings didn't answer ({message})."


def _check_claude():
    if not _fetch_llm_config()["api_key_set"]:
        return "off", "No API key"
    # A call that proves the key works costs money, so this stops at "saved".
    return "ok", "Key saved"


def _check_always():
    return "ok", "No account needed"


# `used_by` holds compose service names.
CLOUD = (
    {
        "id": "google",
        "name": "Google",
        "purpose": "Email and calendar",
        "host": "www.googleapis.com",
        "used_by": ["service-daemon", "sa-awareness"],
        "check": _check_google,
    },
    {
        "id": "openweather",
        "name": "OpenWeather",
        "purpose": "Weather and forecast",
        "host": "api.openweathermap.org",
        "used_by": ["service-environment"],
        "check": _check_weather,
    },
    {
        "id": "smartthings",
        "name": "SmartThings",
        "purpose": "Devices on Samsung's cloud",
        "host": "api.smartthings.com",
        "used_by": ["service-api", "service-device"],
        "check": _check_smartthings,
    },
    {
        "id": "spotify",
        "name": "Spotify",
        "purpose": "Music",
        "host": "api.spotify.com",
        "used_by": ["service-api", "service-daemon", "sa-awareness", "service-user"],
        "check": _check_spotify,
    },
    {
        "id": "claude",
        "name": "Claude",
        "purpose": "Conversation",
        "host": "api.anthropic.com",
        "used_by": ["service-speak"],
        "check": _check_claude,
    },
    {
        "id": "voice",
        "name": "Google voice",
        "purpose": "Backup voice, used only when the built-in one is down",
        "host": "translate.google.co.uk",
        "used_by": ["service-speak"],
        "check": _check_always,
    },
    {
        "id": "github",
        "name": "GitHub",
        "purpose": "Alfr3d updates",
        "host": "api.github.com",
        "used_by": ["service-api"],
        "check": _check_always,
    },
)


def _cloud_node(spec):
    node = {k: v for k, v in spec.items() if k not in ("check", "host")}
    try:
        status, message = spec["check"]()
    except Exception as e:
        logger.error(f"Health check for {spec['id']} failed: {e}")
        status, message = "unknown", "This check didn't finish."
    latency = None
    if status != "off":
        latency = _reach(spec["host"])
        if latency is None:
            status, message = "error", f"{spec['name']} can't be reached from this machine."
    return {**node, "status": status, "message": message, "latency_ms": latency}


# --- Home ----------------------------------------------------------------------------------

# When several entities belong to one physical device, the one people would name it by.
_KIND_ORDER = (
    "light",
    "switch",
    "lock",
    "climate",
    "cover",
    "fan",
    "media_player",
    "camera",
    "binary_sensor",
    "sensor",
)


def _kind_rank(kind):
    return _KIND_ORDER.index(kind) if kind in _KIND_ORDER else len(_KIND_ORDER)


def group_entities(rows):
    """Collapse smart home entities into physical devices.

    A single plug shows up as a switch plus power, voltage and signal sensors. Entities sharing a
    Home Assistant device id, or an ESPHome node, are one device; it is online while any of them
    is. `rows`: dicts with id, name, source, kind, room, online, ha_device_id, esp_entity_id."""
    groups = {}
    for row in rows:
        if row["source"] == "esphome" and row["esp_entity_id"]:
            key = ("esphome", row["esp_entity_id"].split(":")[0])
        elif row["ha_device_id"]:
            key = ("ha", row["ha_device_id"])
        else:
            key = ("entity", row["id"])
        groups.setdefault(key, []).append(row)

    devices = []
    for entities in groups.values():
        main = min(entities, key=lambda e: (_kind_rank(e["kind"]), len(e["name"]), e["id"]))
        devices.append(
            {
                "id": f"smart-{main['id']}",
                "name": main["name"],
                "kind": main["kind"],
                "room": next((e["room"] for e in [main, *entities] if e["room"]), None),
                "via": main["source"],
                "online": any(e["online"] for e in entities),
            }
        )
    return sorted(devices, key=lambda d: (d["room"] or "~", d["name"].lower()))


def _smart_devices():
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute(
            """
            SELECT sd.id, sd.name, sd.source, sd.device_type, sd.room, sd.online,
                   sd.ha_device_id, sd.esp_entity_id, sd.device_id
            FROM smarthome_devices sd
            JOIN (
                SELECT MAX(id) AS id FROM smarthome_devices
                GROUP BY source, COALESCE(ha_entity_id, st_device_id, esp_entity_id)
            ) latest ON latest.id = sd.id
            """
        )
        rows = cursor.fetchall()
    keys = ("id", "name", "source", "kind", "room", "online", "ha_device_id", "esp_entity_id")
    linked = {row[8] for row in rows if row[8] is not None}
    return group_entities([dict(zip(keys, row[:8])) for row in rows]), linked


def _network_devices(linked):
    """Devices found on the home network itself. Phones and laptops of residents and guests are
    left out: they come and go with their owners, and where people are isn't machine health."""
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute(
            """
            SELECT d.id, d.name, dt.type, s.state, d.last_online
            FROM device d
            JOIN states s ON d.state = s.id
            JOIN device_types dt ON d.device_type = dt.id
            JOIN environment e ON d.environment_id = e.id
            WHERE e.name = %s AND dt.type NOT IN ('alfr3d', 'guest', 'resident')
            ORDER BY d.name
            """,
            (os.environ.get("ALFR3D_ENV_NAME"),),
        )
        rows = cursor.fetchall()
    return [
        {
            "id": f"net-{row[0]}",
            "name": row[1] or "Unnamed device",
            "kind": "network" if row[2] == "HW" else row[2],
            "room": None,
            "via": "network",
            "online": row[3] == "online",
            "last_seen": _iso(row[4]) if row[4] and row[4].year > 1000 else None,
        }
        for row in rows
        if row[0] not in linked
    ]


def _check_home_assistant():
    if not ha_utils.is_ha_configured():
        return "off", "Not connected"
    connected, message = ha_utils.test_ha_connection()
    if connected:
        return "ok", "Answering"
    if message == "HTTP 401":
        return "error", "Home Assistant rejected the access token. Add a new one."
    return "error", f"Home Assistant didn't answer ({message})."


HUBS = {
    "homeassistant": {
        "name": "Home Assistant",
        "route": "Over your home network",
        "used_by": ["service-device", "service-api", "service-daemon", "sa-awareness"],
    },
    "smartthings": {
        "name": "SmartThings",
        "route": "Through the SmartThings cloud",
        "used_by": ["service-device", "service-api"],
    },
    "esphome": {
        "name": "ESPHome",
        "route": "Directly, on your home network",
        "used_by": ["service-device", "service-api", "service-daemon"],
    },
    "network": {
        "name": "On the network",
        "route": "Found by the network scan",
        "used_by": ["service-device"],
    },
}


def build_home(devices, ha_check, cloud):
    """Group devices by the route Alfr3d takes to them. When the route itself is down the
    devices' last known state proves nothing, so they become "unknown"."""
    smartthings = next((n for n in cloud if n["id"] == "smartthings"), None)
    checks = {
        "homeassistant": ha_check,
        "smartthings": (smartthings["status"], smartthings["message"]) if smartthings else None,
    }
    groups = []
    for hub_id, hub in HUBS.items():
        members = [d for d in devices if d["via"] == hub_id]
        status, message = checks.get(hub_id) or ("ok", "")
        if status == "off" or (not members and hub_id not in checks):
            continue
        for d in members:
            online = "online" if d["online"] else "offline"
            d["status"] = online if status == "ok" else "unknown"
        groups.append(
            {
                "id": hub_id,
                **hub,
                "status": status,
                "message": message,
                "devices": members,
                "online": sum(d["status"] == "online" for d in members),
            }
        )
    return groups


# --- Everything outside the machine, plus slow upkeep checks, cached together --------------


def _collect_outside():
    with ThreadPoolExecutor(max_workers=8) as pool:
        cloud_jobs = [pool.submit(_cloud_node, spec) for spec in CLOUD]
        ha_job = pool.submit(_check_home_assistant)
        smart_job = pool.submit(_smart_devices)
        learners_job = pool.submit(_learner_fit_health)
        certs_job = pool.submit(tls_health.check)
        release_job = pool.submit(
            _get_cached_or_fetch, _UPDATE_CHECK_CACHE_KEY, _fetch_latest_release, _UPDATE_CHECK_TTL
        )

        cloud = [job.result() for job in cloud_jobs]
        try:
            devices, linked = smart_job.result()
            home = build_home(devices + _network_devices(linked), ha_job.result(), cloud)
        except Exception as e:
            logger.error(f"Reading home devices failed: {e}")
            home = None
        return {
            "cloud": cloud,
            "home": home,
            "learners": learners_job.result(),
            "certs": certs_job.result(),
            "release": release_job.result(),
            "docker_host": _docker_host(),
            "checked_at": time.time(),
        }


def _docker_host():
    """The host's own name and OS, which Docker knows and a container can't see."""
    if not is_docker_available():
        return {}
    env = {**os.environ, "DOCKER_HOST": "unix:///var/run/docker.sock"}
    try:
        out = run_docker_command(
            ["docker", "info", "--format", "{{.Name}}\t{{.OperatingSystem}}"], env
        )
        name, _, system = out.strip().partition("\t")
        return {"hostname": name or None, "os": system or None}
    except Exception as e:
        logger.warning(f"Could not read host identity from docker: {e}")
        return {}


class OutsideCache:
    """Hands back the last result at once and refreshes it in the background when it is old, so
    a cloud service that hangs never holds up the page."""

    def __init__(self, collect, ttl=OUTSIDE_TTL):
        self._collect, self._ttl = collect, ttl
        self._lock = threading.Lock()
        self._value, self._started, self._running = None, None, False

    def get(self):
        with self._lock:
            due = self._started is None or time.monotonic() - self._started > self._ttl
            if due and not self._running:
                self._running, self._started = True, time.monotonic()
                threading.Thread(target=self._refresh, daemon=True).start()
            return self._value

    def _refresh(self):
        value = None
        try:
            value = self._collect()
        except Exception as e:
            logger.error(f"Health map refresh failed: {e}")
        with self._lock:
            self._value, self._running = value, False


_outside = OutsideCache(_collect_outside)


# --- Findings ------------------------------------------------------------------------------


def _finding(severity, node, title, detail):
    return {
        "id": f"{node}:{title}",
        "severity": severity,
        "node": node,
        "title": title,
        "detail": detail,
    }


def _size(n):
    return f"{n / GIB:.0f} GB" if n >= 10 * GIB else f"{n / GIB:.1f} GB"


def disk_level(total, free):
    if free < CRIT_FREE_FRACTION * total or free < CRIT_FREE_BYTES:
        return "critical"
    if free < WARN_FREE_FRACTION * total or free < WARN_FREE_BYTES:
        return "warn"
    return "ok"


def container_status(c):
    """ "ok", "idle", "starting", "warn" or "down", from Docker's verdict and never from load."""
    state = c["state"]
    if c.get("idle"):
        return "idle"
    if state == "exited" and c.get("exit_code") == 0 and c.get("restart_policy") == "no":
        return "idle"  # a one-off job, such as the database migration, that finished
    if state in ("exited", "dead", "restarting") or c["health"] == "unhealthy":
        return "down"
    if state == "created" or c["health"] == "starting":
        return "starting"
    return "ok" if state == "running" else "warn"


def _uptime(c, now):
    try:
        started = datetime.fromisoformat((c.get("started_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0, now - started.timestamp()) if c["state"] == "running" else None


def host_findings(host, history, now):
    out = []
    for disk in host["disks"]:
        level = disk_level(disk["total"], disk["free"])
        if level != "ok":
            out.append(
                _finding(
                    level,
                    "host.disk",
                    f"{disk['label']} is running out of space",
                    f"{_size(disk['free'])} left of {_size(disk['total'])}.",
                )
            )

    memory = host["memory"]
    if memory:
        left = memory["available"] / memory["total"]
        if left < MEMORY_WARN_FRACTION:
            level = "critical" if left < MEMORY_CRIT_FRACTION else "warn"
            out.append(
                _finding(
                    level,
                    "host.memory",
                    "Memory is nearly full",
                    f"{_size(memory['available'])} available of {_size(memory['total'])}.",
                )
            )

    recent = [h["cpu"] for h in history[-CPU_WARN_SAMPLES:]]
    if len(recent) == CPU_WARN_SAMPLES and all(
        v is not None and v >= CPU_WARN_PERCENT for v in recent
    ):
        out.append(
            _finding(
                "warn",
                "host.cpu",
                "The processor has been flat out for five minutes",
                "Replies and automations may lag until it settles.",
            )
        )

    temp = host["temperature"]
    if temp is not None and temp >= TEMP_WARN:
        level = "critical" if temp >= TEMP_CRIT else "warn"
        out.append(
            _finding(
                level,
                "host.cpu",
                f"The processor is at {temp:.0f} °C",
                "Check that the vents are clear and the fan is turning.",
            )
        )

    updates = host["updates"]
    if updates["stale"]:
        out.append(
            _finding(
                "info",
                "host.upkeep",
                "Update and backup checks have stopped",
                "The scheduled check on this machine (setup/host_usage.sh) hasn't run "
                "for over 12 hours.",
            )
        )
    else:
        if updates["security"]:
            n = updates["security"]
            out.append(
                _finding(
                    "warn",
                    "host.upkeep",
                    f"{n} security update{'s' if n > 1 else ''} waiting",
                    f"{updates['total']} updates in all are ready to install.",
                )
            )
        if updates["reboot_required"]:
            out.append(
                _finding(
                    "info",
                    "host.upkeep",
                    "Restart the machine to finish updating",
                    "An installed update, such as a new kernel, only takes effect after a "
                    "restart.",
                )
            )

    if host["backup"]:
        age = now - host["backup"]["newest_epoch"]
        if age >= BACKUP_WARN_SECONDS:
            out.append(
                _finding(
                    "critical" if age >= BACKUP_CRITICAL_SECONDS else "warn",
                    "host.upkeep",
                    f"The last database backup is {round(age / HOUR)} hours old",
                    "A new one is expected every night. See ~/db_backups/backup.log.",
                )
            )
    cert = (host["certs"] or {}).get("status")
    if cert in ("expired", "expiring"):
        worst = min(
            (c for c in host["certs"]["certs"] if "days_left" in c), key=lambda c: c["days_left"]
        )
        out.append(
            _finding(
                "critical" if cert == "expired" else "warn",
                "host.upkeep",
                "The secure connection certificate "
                + ("has expired" if cert == "expired" else "is about to expire"),
                f"For {worst['name']}. Devices will refuse to connect without a valid one.",
            )
        )
    stale = (host["learners"] or {}).get("stale") or []
    if stale:
        out.append(
            _finding(
                "warn",
                "host.upkeep",
                "Alfr3d has stopped learning some habits",
                "Not updated lately: " + ", ".join(s["learner"] for s in stale[:4]) + ".",
            )
        )
    return out


def container_findings(containers):
    if containers is None:
        return [
            _finding(
                "warn",
                "containers",
                "Alfr3d's services can't be checked",
                "Docker isn't answering, so nothing here can say what is running.",
            )
        ]
    out = []
    for c in containers:
        node = f"container.{c['name']}"
        if c["status"] == "down":
            if c["health"] == "unhealthy" and c["state"] == "running":
                detail = "It is running but failing its own health check."
            elif c["state"] == "restarting":
                detail = "It keeps stopping and Docker keeps restarting it."
            else:
                detail = f"It stopped with exit code {c.get('exit_code')}."
            out.append(_finding("critical", node, f"{c['label']} is down", detail))
        elif c["status"] == "warn":
            out.append(_finding("warn", node, f"{c['label']} is {c['state']}", "It isn't working."))
        elif (
            c["restarts"] >= RESTART_LOOP_COUNT
            and c["uptime_seconds"] is not None
            and c["uptime_seconds"] < RESTART_LOOP_UPTIME
        ):
            out.append(
                _finding(
                    "warn",
                    node,
                    f"{c['label']} keeps restarting",
                    f"{c['restarts']} restarts, the last within the hour.",
                )
            )
    return out


def outside_findings(cloud, home):
    out = []
    reachable = [n for n in cloud if n["status"] != "off"]
    if reachable and all(n["latency_ms"] is None for n in reachable):
        # One cause, one line: seven cloud services didn't fail separately.
        out.append(
            _finding(
                "critical",
                "cloud",
                "This machine is offline",
                "No cloud service can be reached. Local devices keep working.",
            )
        )
    else:
        for n in cloud:
            if n["status"] == "error":
                title = f"{n['name']} isn't working"
                out.append(_finding("warn", f"cloud.{n['id']}", title, n["message"]))

    for hub in home or []:
        node = f"home.{hub['id']}"
        if hub["status"] == "error":
            if hub["id"] != "smartthings":  # already reported on its cloud side
                title = f"{hub['name']} isn't answering"
                out.append(_finding("warn", node, title, hub["message"]))
            continue
        offline = [d for d in hub["devices"] if d["status"] == "offline"]
        for d in offline:
            if d["kind"] == "camera":
                title = f"Camera offline: {d['name']}"
                out.append(_finding("warn", node, title, "It isn't sending a picture."))
        # Lamps get switched off at the wall and TVs sleep, so this informs and doesn't alarm.
        # Things seen by the network scan come and go too often to mention at all.
        others = [d["name"] for d in offline if d["kind"] != "camera"]
        if others and hub["id"] != "network":
            n = len(others)
            more = f" and {n - 3} more" if n > 3 else ""
            out.append(
                _finding(
                    "info",
                    node,
                    f"{n} {hub['name']} device{'s' if n > 1 else ''} not responding",
                    ", ".join(others[:3]) + more + ".",
                )
            )
    return out


# --- Assembly ------------------------------------------------------------------------------

# What each compose service does, in the words a person who didn't write it would use.
SERVICES = {
    "nginx": ("Front door", "entry"),
    "service-frontend": ("Web app", "entry"),
    "service-api": ("API", "entry"),
    "service-user": ("People", "core"),
    "service-device": ("Devices", "core"),
    "service-environment": ("Weather and place", "core"),
    "service-speak": ("Voice", "core"),
    "service-voice": ("Voice engine", "core"),
    "service-daemon": ("Routines", "core"),
    "sa-awareness": ("Awareness", "mind"),
    "sa-learner": ("Learning", "mind"),
    "mysql": ("Database", "data"),
    "redis": ("Cache", "data"),
    "kafka": ("Message bus", "data"),
    "zookeeper": ("Message bus keeper", "data"),
    "routing": ("Travel times", "data"),
    "service-tls": ("Certificates", "job"),
    "service-updater": ("Updater", "job"),
    "migrate": ("Database migration", "job"),
}


def describe_containers(details, now):
    if details is None:
        return None
    containers = []
    for c in details:
        service = c.get("service") or c["name"]
        label, tier = SERVICES.get(service, (service, "other"))
        keep = {k: v for k, v in c.items() if k not in ("idle", "ondemand", "started_at")}
        containers.append(
            {
                **keep,
                "service": service,
                "label": label,
                "tier": tier,
                "status": container_status(c),
                "uptime_seconds": _uptime(c, now),
            }
        )
    return containers


def build_host(outside, now):
    reading, history = host_metrics.sampler.snapshot()
    reading = reading or {}
    identity = host_metrics.read_identity()
    snap = host_metrics.read_snapshot()
    stale = bool(snap) and now - snap["taken_at"] > SNAPSHOT_MAX_AGE
    updates = (snap or {}).get("updates") or {}
    backup = (snap or {}).get("backup")
    outside = outside or {}
    host = {
        "hostname": None,
        "os": None,
        **(outside.get("docker_host") or {}),
        **{k: identity[k] for k in ("model", "kernel", "cpu_model", "drives")},
        "uptime_seconds": host_metrics.read_uptime(),
        "load": host_metrics.read_load(),
        "cpu_percent": reading.get("cpu_percent"),
        "cpu_iowait": reading.get("cpu_iowait"),
        "cpu_cores": reading.get("cpu_cores", []),
        "temperature": reading.get("temperature"),
        "memory": reading.get("memory"),
        "disks": host_metrics.read_filesystems(),
        "disk_read": reading.get("disk_read"),
        "disk_write": reading.get("disk_write"),
        "disk_busy": reading.get("disk_busy"),
        "net_rx": reading.get("net_rx"),
        "net_tx": reading.get("net_tx"),
        "updates": {
            "checked_at": _iso(snap["taken_at"]) if snap else None,
            "stale": stale,
            "total": updates.get("total"),
            "security": updates.get("security"),
            "reboot_required": (snap or {}).get("reboot_required"),
            "lists_at": _iso(updates.get("lists_at")),
            "kernel_installed": (snap or {}).get("kernel_installed"),
        },
        "backup": (
            {
                "newest_at": _iso(backup["newest_at"]),
                "newest_epoch": backup["newest_at"],
                "count": backup["count"],
            }
            if backup
            else None
        ),
        "certs": outside.get("certs"),
        "learners": outside.get("learners"),
    }
    return host, history


def build_map(details, outside, now=None):
    now = time.time() if now is None else now
    release = (outside or {}).get("release") or {}
    host, history = build_host(outside, now)
    containers = describe_containers(details, now)
    findings = host_findings(host, history, now) + container_findings(containers)
    if outside:
        findings += outside_findings(outside["cloud"], outside["home"])
    findings.sort(key=lambda f: -SEVERITY[f["severity"]])
    return {
        "generated_at": _iso(now),
        "overall": findings[0]["severity"] if findings else "ok",
        "findings": findings,
        "alfr3d": {
            "version": read_version(),
            "latest": release.get("latest_tag") or None,
            "update_available": release.get("update_available", False),
        },
        "host": host,
        "history": {"interval_seconds": host_metrics.SAMPLE_SECONDS, "samples": history},
        "containers": containers,
        # None until the first check finishes, a few seconds after the map is first opened.
        "cloud": outside["cloud"] if outside else None,
        "home": outside["home"] if outside else None,
        "outside_checked_at": _iso(outside["checked_at"]) if outside else None,
    }


@router.get("/system/health-map")
async def get_health_map(_perm=Depends(require_permission("system", "view_health"))):
    details, _age = latest_container_details()
    outside = _outside.get()
    return await asyncio.to_thread(build_map, details, outside)
