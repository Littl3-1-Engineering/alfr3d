"""Container monitoring routes and background task."""

import asyncio
import logging
import os
import random
import re
import subprocess
import time
from fastapi import APIRouter, HTTPException

from dependencies import is_docker_available, manager, run_docker_command, parse_docker_json

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["containers"])


# "docker stats" reports CPU as a percentage of a single core, so a container using two
# cores reads 200%. Normalize against the host's core count to keep the value in 0-100.
_ncpu_cache = {"value": None}


def _host_ncpu(env) -> int:
    if _ncpu_cache["value"] is None:
        ncpu = 0
        try:
            output = run_docker_command(["docker", "info", "--format", "{{.NCPU}}"], env)
            ncpu = int(output.strip())
        except (subprocess.SubprocessError, ValueError) as e:
            logger.warning(f"Could not read host CPU count from docker ({e}), using os.cpu_count()")
        _ncpu_cache["value"] = ncpu if ncpu > 0 else (os.cpu_count() or 1)
    return _ncpu_cache["value"]


def _mock_container_metrics() -> list:
    def sample(name, cpu_range, mem_range):
        return {
            "name": name,
            "cpu": round(random.uniform(*cpu_range), 1),
            "mem": round(random.uniform(*mem_range), 1),
            "state": "running",
            "health": "healthy",
            "restarts": 0,
            "ondemand": False,
            "idle": False,
        }

    return [
        sample("alfr3d-service-user-1", (5, 20), (30, 60)),
        sample("alfr3d-service-device-1", (3, 15), (25, 45)),
        sample("alfr3d-service-environment-1", (8, 25), (35, 55)),
        sample("alfr3d-service-daemon-1", (2, 10), (20, 35)),
        sample("alfr3d-service-api-1", (1, 8), (15, 30)),
        sample("alfr3d-service-frontend-1", (5, 15), (40, 70)),
        sample("alfr3d-mysql-1", (10, 30), (50, 80)),
        sample("alfr3d-zookeeper-1", (2, 8), (20, 40)),
        sample("alfr3d-kafka-1", (15, 35), (60, 90)),
    ]


_SIZE_RE = re.compile(r"\s*([\d.]+)\s*([kKMGTP]?)(i?)B")
_SIZE_EXP = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}


def _parse_size(text: str) -> int | None:
    """Docker's human sizes to bytes. Memory is printed in binary units ("1.5GiB"), network and
    disk totals in decimal ones ("3.2MB")."""
    m = _SIZE_RE.match(text or "")
    if not m:
        return None
    base = 1024 if m.group(3) else 1000
    return int(float(m.group(1)) * base ** _SIZE_EXP[m.group(2).upper()])


def _split_pair(text: str) -> tuple:
    left, _, right = text.partition("/")
    return _parse_size(left), _parse_size(right)


def _fetch_stats(env) -> dict:
    """CPU/memory for every running container, in a single docker call.

    Querying one container at a time costs a full ~2s docker round trip each, which is
    what used to stretch the 10s collection interval out to 30s.
    """
    stats = {}
    try:
        output = run_docker_command(
            [
                "docker",
                "stats",
                "--no-stream",
                "--format",
                "{{.Name}},{{.CPUPerc}},{{.MemPerc}},{{.MemUsage}},{{.NetIO}},{{.BlockIO}}",
            ],
            env,
        )
    except subprocess.SubprocessError as e:
        logger.warning(f"Could not read container stats: {e}")
        return stats

    ncpu = _host_ncpu(env)
    for line in output.strip().split("\n"):
        parts = line.strip().split(",")
        if len(parts) < 3:
            continue
        try:
            cpu, mem = float(parts[1].rstrip("%")) / ncpu, float(parts[2].rstrip("%"))
        except ValueError:
            continue
        # Byte columns read "used / limit" and "in / out"; absent on a docker too old to have them.
        extra = [_split_pair(p) for p in parts[3:6]] + [(None, None)] * 3
        stats[parts[0]] = {
            "cpu": cpu,
            "mem": mem,
            "mem_bytes": extra[0][0],
            "net_rx_bytes": extra[1][0],
            "net_tx_bytes": extra[1][1],
            "disk_read_bytes": extra[2][0],
            "disk_write_bytes": extra[2][1],
        }
    return stats


# Compose label for services that are meant to be stopped most of the time (run-once containers
# like service-tls). Set in docker-compose.yml; absent everywhere else.
ONDEMAND_LABEL = "alfr3d.ondemand"


def _fetch_states(names: list, env) -> dict:
    """Lifecycle state, healthcheck verdict, restart count, on-demand flag, exit code, start time,
    image and compose wiring, in a single docker call."""
    states = {}
    fmt = (
        "{{.Name}},{{.State.Status}},"
        "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}},"
        "{{.RestartCount}},"
        f'{{{{index .Config.Labels "{ONDEMAND_LABEL}"}}}},'
        "{{.State.ExitCode}},{{.State.StartedAt}},{{.Config.Image}},"
        '{{.HostConfig.RestartPolicy.Name}},{{index .Config.Labels "com.docker.compose.service"}},'
        # Last on purpose: this label is itself a comma-separated list.
        '{{index .Config.Labels "com.docker.compose.depends_on"}}'
    )
    try:
        output = run_docker_command(["docker", "inspect", "--format", fmt] + names, env)
    except subprocess.SubprocessError as e:
        logger.warning(f"Could not inspect containers: {e}")
        return states

    for line in output.strip().split("\n"):
        parts = line.strip().split(",")
        if len(parts) < 6:
            continue
        try:
            restarts = int(parts[3])
        except ValueError:
            restarts = 0
        try:
            exit_code = int(parts[5])
        except ValueError:
            exit_code = 0
        parts += [""] * (11 - len(parts))
        states[parts[0].lstrip("/")] = {
            "state": parts[1],
            "health": parts[2],
            "restarts": restarts,
            "ondemand": parts[4].strip().lower() == "true",
            "exit_code": exit_code,
            # Docker writes year 1 for a container that has never started.
            "started_at": None if parts[6].startswith("0001") else parts[6] or None,
            "image": parts[7] or None,
            "restart_policy": parts[8] or None,
            "service": parts[9] or None,
            # "kafka:service_healthy:false,mysql:service_started:false"
            "depends_on": sorted({d.split(":")[0] for d in parts[10:] if d.split(":")[0]}),
        }
    return states


# The keys /api/containers and the `containers` broadcast have always carried. Anyone signed in,
# guests included, receives those, so the extra detail stays behind /api/system/health-map.
_PUBLIC_KEYS = ("name", "cpu", "mem", "state", "health", "restarts", "ondemand", "idle")

# Newest successful collection, so the health map can read it without a second docker round trip.
_latest = {"at": 0.0, "containers": None}


def latest_container_details(max_age: float = 45) -> tuple:
    """(containers, age_seconds) from the background collector, or (None, None) when Docker
    can't be read or the collector has stalled. Never mock data."""
    age = time.monotonic() - _latest["at"]
    if _latest["containers"] is None or age > max_age:
        return None, None
    return _latest["containers"], age


def _collect_details() -> list:
    env = os.environ.copy()
    env["DOCKER_HOST"] = "unix:///var/run/docker.sock"

    output = run_docker_command(["docker", "ps", "-a", "--format", "{{json .}}"], env)
    # Containers recreated out of band pick up a hash prefix (2a2c09387c6c_alfr3d-mysql-1),
    # so match "alfr3d" anywhere in the name rather than only at the start.
    names = [
        name
        for name in (c.get("Names", "").split(",")[0] for c in parse_docker_json(output))
        if "alfr3d" in name
    ]
    if not names:
        return []

    stats = _fetch_stats(env)
    states = _fetch_states(names, env)
    unknown = {
        "state": "unknown",
        "health": "none",
        "restarts": 0,
        "ondemand": False,
        "exit_code": 0,
    }

    containers = []
    for name in names:
        usage = stats.get(name, {})
        state = states.get(name, unknown)
        containers.append(
            {
                **usage,
                **state,
                "name": name,
                "cpu": round(usage.get("cpu", 0.0), 1),
                "mem": round(usage.get("mem", 0.0), 1),
                # Stopped on purpose and finished cleanly. A non-zero exit on an on-demand
                # container is a real failure and stays "down".
                "idle": state["ondemand"]
                and state["state"] == "exited"
                and state["exit_code"] == 0,
            }
        )
    return containers


def fetch_container_metrics() -> list:
    """Per-container utilization plus Docker's own health verdict.

    A container labelled `alfr3d.ondemand` that exited 0 is reported `idle: true` (run-once
    services such as service-tls), so consumers don't mistake it for an outage.

    CPU/memory are reported as utilization only. Health is whatever Docker says it is --
    deriving it from resource usage would call a busy container a dying one, which is how
    a Kafka healthcheck burst used to render as 0%/CRITICAL.
    """
    if not is_docker_available():
        return _mock_container_metrics()
    details = _collect_details()
    _latest.update(at=time.monotonic(), containers=details)
    return [{k: c[k] for k in _PUBLIC_KEYS} for c in details]


async def collect_container_metrics():
    while True:
        try:
            containers = await asyncio.get_event_loop().run_in_executor(
                None, fetch_container_metrics
            )
            logger.info(f"Broadcasting {len(containers)} containers via WebSocket")
            await manager.broadcast("containers", containers)
        except Exception as e:
            logger.error(f"Error collecting container metrics: {str(e)}")
        await asyncio.sleep(10)


@router.get("/containers")
async def get_containers():
    try:
        containers = await asyncio.get_event_loop().run_in_executor(None, fetch_container_metrics)
        logger.info(f"Returning {len(containers)} containers")
        return containers
    except Exception as e:
        logger.error(f"Error fetching containers: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
