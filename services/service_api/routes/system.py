"""System administration routes: network, database, config editor, service control."""

import asyncio
import logging
import os
import re
import socket
import subprocess

from common import jsonutil  # noqa: E402
import requests
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

import update_service
from dependencies import (
    _cache,
    db_connection,
    is_docker_available,
    manager,
    read_version,
    run_docker_command,
)
from auth import password_utils
from auth.dependencies import CurrentUser, require_permission
from models import UpdateStartRequest

logger = logging.getLogger("ApiLog")
router = APIRouter(prefix="/api", tags=["system"])

# Docker container names accept a wider charset than we want to hand to the docker CLI;
# restrict to the alfr3d-managed containers so a caller can't pass docker flags or target
# unrelated containers on the host.
SERVICE_NAME_RE = re.compile(r"^alfr3d[a-zA-Z0-9_.-]*$")


def _run(command: list, env=None):
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=15, env=env)
        return result.stdout.strip()
    except Exception as e:
        logger.error(f"Error running {' '.join(command)}: {e}")
        return None


def _get_ip():
    for cmd in (
        ["hostname", "-I"],
        ["sh", "-c", "hostname -I"],
    ):
        out = _run(cmd)
        if out:
            parts = out.split()
            return parts[0]
    return socket.gethostbyname(socket.gethostname())


@router.get("/system/network")
async def get_network():
    try:
        hostname = socket.gethostname()
        ip = _get_ip()
        dns = _run(
            ["sh", "-c", "cat /etc/resolv.conf | grep nameserver | head -1 | awk '{print $2}'"]
        )
        gateway = _run(["sh", "-c", "ip route | grep default | awk '{print $3}' | head -1"])
        return {
            "hostname": hostname,
            "ip": ip,
            "dns": dns or "",
            "gateway": gateway or "",
        }
    except Exception as e:
        logger.error(f"Error fetching network info: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


GITHUB_LATEST_RELEASE_URL = (
    "https://api.github.com/repos/Littl3-1-Engineering/alfr3d/releases/latest"
)
_UPDATE_CHECK_CACHE_KEY = "api:system:latest_release"
_UPDATE_CHECK_TTL = 6 * 60 * 60  # releases don't ship more than a few times a week
_UPDATE_CHECK_RETRY_TTL = 5 * 60  # a failed check must not hide a release for six hours


def _fetch_latest_release() -> dict | None:
    try:
        resp = requests.get(
            GITHUB_LATEST_RELEASE_URL,
            headers={
                "User-Agent": "alfr3d-service-api",
                "Accept": "application/vnd.github+json",
            },
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
        latest_tag = data.get("tag_name", "")
        return {
            "latest_tag": latest_tag,
            "latest_title": data.get("name") or latest_tag,
            "release_notes_url": data.get("html_url", ""),
            "release_body": data.get("body", ""),
            "published_at": data.get("published_at", ""),
        }
    except Exception as e:
        logger.warning(f"Error checking for new release: {str(e)}")
        return None


@router.get("/system/update-check")
def get_update_check():
    release = _cache.get(_UPDATE_CHECK_CACHE_KEY)
    if release is None:
        fetched = _fetch_latest_release()
        release = fetched or {
            "latest_tag": "",
            "latest_title": "",
            "release_notes_url": "",
            "release_body": "",
            "published_at": "",
        }
        _cache.set(
            _UPDATE_CHECK_CACHE_KEY,
            release,
            _UPDATE_CHECK_TTL if fetched else _UPDATE_CHECK_RETRY_TTL,
        )
    # The running version is never cached with the release: Redis outlives the update, and a cached
    # "0.5.0" would keep offering the version that was just installed.
    current_version = read_version()
    return {
        "current_version": current_version,
        **release,
        "update_available": update_service.is_newer(release["latest_tag"], current_version),
    }


def _table_counts():
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute(
            "SELECT table_name, table_rows FROM information_schema.tables "
            "WHERE table_schema = DATABASE() ORDER BY table_name"
        )
        rows = cursor.fetchall()
    return [{"name": row[0], "rows": row[1]} for row in rows]


@router.get("/system/database")
async def get_database():
    try:
        with db_connection() as db:
            cursor = db.cursor()
            cursor.execute("SELECT VERSION()")
            version = cursor.fetchone()[0]
        tables = await asyncio.get_event_loop().run_in_executor(None, _table_counts)
        return {"connected": True, "version": version, "tables": tables}
    except Exception as e:
        logger.error(f"Error fetching database info: {str(e)}")
        return {
            "connected": False,
            "version": "",
            "tables": [],
            "error": "Failed to fetch database info",
        }


@router.post("/system/database/backup")
def backup_database(_perm=Depends(require_permission("system", "backup"))):
    # Not async: a large database takes minutes, and the event loop has to keep answering.
    try:
        filename = update_service.back_up_database()
        return {"message": "Database backup completed", "file": os.path.basename(filename)}
    except Exception as e:
        logger.error(f"Error backing up database: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


CONFIG_PATH = "/etc/alfr3d/config.json"


def _read_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r") as f:
            return f.read()
    return "{}"


@router.get("/system/config")
async def get_config():
    try:
        return {"path": CONFIG_PATH, "content": _read_config()}
    except Exception as e:
        logger.error(f"Error reading config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/system/config")
async def save_config(data: dict, _perm=Depends(require_permission("system", "update_config"))):
    try:
        content = data.get("content")
        if content is None:
            raise HTTPException(status_code=400, detail="content is required")
        parsed = jsonutil.loads(content)
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            f.write(jsonutil.dumps(parsed, indent=2).decode())
        return {"message": "Config saved", "path": CONFIG_PATH}
    except jsonutil.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {str(e)}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error saving config: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/system/services")
async def get_services():
    try:
        if not is_docker_available():
            return [
                {"name": "api", "status": "running"},
                {"name": "daemon", "status": "running"},
                {"name": "frontend", "status": "running"},
                {"name": "environment", "status": "running"},
            ]
        env = os.environ.copy()
        env["DOCKER_HOST"] = "unix:///var/run/docker.sock"
        output = run_docker_command(
            [
                "docker",
                "ps",
                "-a",
                "--format",
                '{{.Names}}\t{{.Status}}\t{{.Label "alfr3d.ondemand"}}',
            ],
            env,
        )
        services = []
        for line in output.strip().split("\n"):
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 2 or not parts[0].startswith("alfr3d"):
                continue
            status = "running" if "Up" in parts[1] else "stopped"
            # Run-once services (alfr3d.ondemand, e.g. service-tls) that finished cleanly are
            # stopped on purpose, not down.
            ondemand = len(parts) > 2 and parts[2].strip().lower() == "true"
            if ondemand and parts[1].startswith("Exited (0)"):
                status = "idle"
            services.append({"name": parts[0], "status": status})
        return services
    except Exception as e:
        logger.error(f"Error fetching services: {str(e)}")
        return []


@router.post("/system/services/{service_name}/restart")
async def restart_service(
    service_name: str, _perm=Depends(require_permission("system", "restart_service"))
):
    if not SERVICE_NAME_RE.match(service_name):
        raise HTTPException(status_code=400, detail="Invalid service name")
    try:
        if not is_docker_available():
            return {"message": f"Restart requested for {service_name} (docker unavailable)"}
        env = os.environ.copy()
        env["DOCKER_HOST"] = "unix:///var/run/docker.sock"
        output = run_docker_command(["docker", "restart", service_name], env)
        return {"message": f"Restart triggered: {service_name}", "output": output}
    except Exception as e:
        logger.error(f"Error restarting service {service_name}: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


# Self-service update execution (todo/todo_selfservice_release_update.md). service-api never runs
# `git` or `docker compose build` itself: update_service.py starts a one-shot updater container and
# reports whatever that container writes to the shared status file.
@router.post("/system/update/start")
def start_update(
    data: UpdateStartRequest,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_permission("system", "update")),
):
    # Re-proving the caller's own password is the second checkpoint alongside the frontend's
    # release-notes confirm dialog. Checked before anything else runs.
    with db_connection() as db:
        cursor = db.cursor()
        cursor.execute("SELECT password_hash FROM user WHERE id = %s", (user.id,))
        row = cursor.fetchone()
    if not row or not password_utils.verify_password(data.current_password, row[0]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    tag = data.target_tag
    if not update_service.TAG_RE.fullmatch(tag):
        raise HTTPException(status_code=400, detail="That is not a release version")
    # The same version is allowed: that is how an update that was cut off is finished.
    if update_service.is_newer(read_version(), tag):
        raise HTTPException(status_code=400, detail=f"{tag} is older than the running version")
    if not update_service.claim(tag):
        raise HTTPException(status_code=409, detail="An update is already running")

    # Starting the updater can take a minute the first time (its image is built), so it runs after
    # the response. A failure there shows up in the status like any other failed step.
    background.add_task(update_service.launch, tag)
    return {"message": "Update started", "target_tag": tag}


@router.get("/system/update/status")
def get_update_status():
    return update_service.current_status() or {"state": "idle"}


async def broadcast_update_status():
    """Re-publishes the updater container's status file over the existing WebSocket manager.
    The ephemeral updater container has no FastAPI app of its own and can't call
    manager.broadcast() directly -- polling here keeps its job to exactly "run the update, write
    a file," nothing network-facing. Backs off to a slower interval when idle so this doesn't
    burn CPU polling a static file between updates, which happen a few times a week."""
    loop = asyncio.get_running_loop()
    while True:
        status = await loop.run_in_executor(None, update_service.current_status)
        interval = 15
        if status is not None:
            await manager.broadcast("update_status", status)
            if status.get("state") == "running":
                interval = 3
        await asyncio.sleep(interval)
