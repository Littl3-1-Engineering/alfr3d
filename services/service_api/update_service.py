"""Starts the one-shot updater container and says how it is doing.

The update itself is services/service_updater/run_update.sh. This module only finds out where the
install lives, starts that script, and turns its status file into an answer that is true even when
the updater never started or was killed halfway.
"""

import glob
import json
import logging
import os
import re
import socket
import subprocess
import threading
import uuid
from datetime import datetime, timezone

from common import jsonutil  # noqa: E402

logger = logging.getLogger("ApiLog")

STATUS_FILE_PATH = "/status/update_status.json"
BACKUP_DIR = "/backups"
KEEP_BACKUPS = 5
# This repo as service-api sees it (docker-compose.yml mounts it read-only).
PROJECT_DIR = "/project"
UPDATER_SOURCE = "services/service_updater"

TAG_RE = re.compile(r"v\d+\.\d+\.\d+")

_lock = threading.RLock()
# The update this process is starting or has started. Covers the time before the updater's first
# status write, when the file still describes the previous update.
_launch: dict | None = None


class UpdateError(Exception):
    """Shown to the user as it is."""


def _version(text: str):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", (text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(candidate: str, current: str) -> bool:
    """False when either isn't a plain release number, so an odd tag is never offered."""
    a, b = _version(candidate), _version(current)
    return bool(a and b and a > b)


def _docker_env() -> dict:
    # DOCKER_CONFIG: this user has no home folder, and `docker build` insists on writing to it.
    return {
        **os.environ,
        "DOCKER_HOST": "unix:///var/run/docker.sock",
        "DOCKER_CONFIG": "/tmp/docker-config",
    }


def _docker(*args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=timeout, env=_docker_env()
        )
    except FileNotFoundError:
        raise UpdateError("Docker is not available to the API service")
    except subprocess.TimeoutExpired:
        raise UpdateError(f"Docker did not answer within {timeout} seconds")


def _own_container() -> dict:
    """This container as Docker sees it: {"labels": ..., "mounts": {path inside: mount}}."""
    template = '{"labels":{{json .Config.Labels}},"mounts":{{json .Mounts}}}'
    result = _docker("inspect", "--type", "container", "--format", template, socket.gethostname())
    if result.returncode != 0:
        return {"labels": {}, "mounts": {}}
    data = json.loads(result.stdout)
    return {
        "labels": data["labels"] or {},
        "mounts": {m["Destination"]: m for m in data["mounts"] or []},
    }


def _install() -> dict:
    """Where this install lives on the host. Docker's own answer comes first: .env is written by
    hand, and HOST_REPO_PATH in .env.example is only a placeholder."""
    own = _own_container()
    project = own["labels"].get("com.docker.compose.project") or os.environ.get(
        "COMPOSE_PROJECT_NAME", "alfr3d"
    )
    repo_path = own["mounts"].get(PROJECT_DIR, {}).get("Source") or os.environ.get("HOST_REPO_PATH")
    if not repo_path:
        raise UpdateError("The folder ALFR3D is installed in could not be found")

    def volume(path, name):
        return own["mounts"].get(path, {}).get("Name") or f"{project}_{name}"

    return {
        "project": project,
        "repo_path": repo_path,
        "status_volume": volume("/status", "update_status_data"),
        "backup_volume": volume("/backups", "db_backups"),
    }


def _project() -> str:
    return _own_container()["labels"].get("com.docker.compose.project") or os.environ.get(
        "COMPOSE_PROJECT_NAME", "alfr3d"
    )


def _container_name(project: str) -> str:
    return f"{project}-updater-run"


def _updater_alive() -> bool | None:
    """None when Docker can't say, which must never be read as "the update died"."""
    try:
        name = _container_name(_project())
        result = _docker("ps", "--filter", f"name=^/{name}$", "--format", "{{.Names}}")
    except (UpdateError, ValueError, KeyError):
        return None
    if result.returncode != 0:
        return None
    return name in result.stdout.split()


def _read_status_file() -> dict | None:
    try:
        with open(STATUS_FILE_PATH, "rb") as f:
            return jsonutil.loads(f.read())
    except (OSError, jsonutil.JSONDecodeError):
        return None


def _status(state: str, phase: str, tag: str, message: str) -> dict:
    return {
        "state": state,
        "phase": phase,
        "target_tag": tag,
        "message": message,
        "details": "",
        "backup_file": "",
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def current_status() -> dict | None:
    status = _read_status_file()
    launch = _launch
    if launch is not None and (status is None or status.get("run_id") != launch["run_id"]):
        if launch["started"] and _updater_alive() is False:
            # It may have written its first status, or finished, between the two reads.
            status = _read_status_file()
            if status is None or status.get("run_id") != launch["run_id"]:
                _finish_launch(launch, "The updater stopped before it could begin. Try again.")
                return launch["status"]
            return status
        # A failed start is old news once a later update, started from a terminal, has written.
        ended = launch["status"]["state"] != "running"
        if not (ended and status and status["updated_at"] > launch["status"]["updated_at"]):
            return launch["status"]

    if status is not None and status.get("state") == "running" and _updater_alive() is False:
        status = _read_status_file() or status
        if status.get("state") == "running":
            # Its own updated_at stays: the banner remembers a dismissal by it.
            return {
                **status,
                "state": "failed",
                "message": "The update was interrupted, by a restart or a power cut. Try again to "
                "finish it.",
            }
    return status


def _finish_launch(launch: dict, message: str):
    with _lock:
        if launch["status"]["state"] == "running":
            launch["status"] = _status("failed", "prepare", launch["tag"], message)


def claim(tag: str) -> bool:
    """Reserves the one update slot. False when an update is already on its way."""
    global _launch
    with _lock:
        if (current_status() or {}).get("state") == "running" or _updater_alive():
            return False
        _launch = {
            "run_id": uuid.uuid4().hex,
            "tag": tag,
            "started": False,
            "status": _status("running", "prepare", tag, "Getting the updater ready"),
        }
        return True


def launch(tag: str):
    """Starts the updater for the claimed slot. Never raises: the outcome is the status."""
    current = _launch
    try:
        _start_container(tag, current["run_id"])
        current["started"] = True
    except UpdateError as e:
        logger.error(f"Update to {tag} did not start: {e}")
        _finish_launch(current, f"{e}. Nothing was changed.")
    except Exception as e:
        logger.exception(f"Update to {tag} did not start")
        _finish_launch(current, f"The updater could not be started: {e}. Nothing was changed.")


def _start_container(tag: str, run_id: str):
    install = _install()
    project = install["project"]
    image = f"{project}-service-updater:latest"

    # A plain `docker compose build` skips this image (profiles: ["tools"]), so on many installs it
    # is missing or old. It only holds tools; an old one is good enough when this build can't run.
    try:
        build = _docker("build", "-t", image, f"{PROJECT_DIR}/{UPDATER_SOURCE}", timeout=600)
        error = build.stderr if build.returncode != 0 else ""
    except UpdateError as e:
        error = str(e)
    if error:
        logger.warning(f"Building the updater image failed: {error[-2000:]}")
        if _docker("image", "inspect", image).returncode != 0:
            reason = (error.strip().splitlines() or ["no reason given"])[-1][:300]
            raise UpdateError(f"The updater could not be built ({reason})")

    # Left over when the machine lost power during an update. claim() made sure it isn't running.
    _docker("rm", "-f", _container_name(project))

    repo = install["repo_path"]
    result = _docker(
        "run",
        "-d",
        "--rm",
        "--name",
        _container_name(project),
        # The same path inside as on the host, not /repo: docker compose resolves relative bind
        # mounts (./nginx.conf, ./certs) against its own folder and the *host's* daemon opens them.
        "-v",
        f"{repo}:{repo}",
        "-v",
        "/var/run/docker.sock:/var/run/docker.sock",
        "-v",
        f"{install['status_volume']}:/status",
        "-v",
        f"{install['backup_volume']}:/backups",
        # The script from the checkout, not the copy in the image, which may be an older one.
        "-v",
        f"{repo}/{UPDATER_SOURCE}/run_update.sh:/run_update.sh:ro",
        "-e",
        f"TARGET_TAG={tag}",
        "-e",
        f"RUN_ID={run_id}",
        "-e",
        f"HOST_REPO_PATH={repo}",
        "-e",
        f"COMPOSE_PROJECT_NAME={project}",
        "--entrypoint",
        "bash",
        image,
        "/run_update.sh",
        timeout=60,
    )
    if result.returncode != 0:
        raise UpdateError(f"The updater could not be started: {result.stderr.strip()}")


def back_up_database() -> str:
    """Writes a verified, gzipped dump to BACKUP_DIR and returns its path. mysqldump runs in the
    database container: this image has no client, and that one always matches the server."""
    found = _docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={_project()}",
        "--filter",
        "label=com.docker.compose.service=mysql",
        "--format",
        "{{.ID}}",
    )
    container = found.stdout.split()[0] if found.returncode == 0 and found.stdout.split() else None
    if not container:
        raise UpdateError("The database container is not running")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final = f"{BACKUP_DIR}/manual_{stamp}.sql.gz"
    part = f"{final}.part"
    # Credentials come from the database container's own environment and never leave it.
    dump = (
        'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" exec mysqldump -uroot --routines --events --triggers '
        '--single-transaction --quick --no-tablespaces "$MYSQL_DATABASE"'
    )
    # mysqldump writes "Dump completed" only when it ran to the end.
    script = (
        'set -o pipefail; docker exec "$1" sh -c "$3" | gzip -c > "$2" '
        '&& gzip -dc "$2" | tail -n 3 | grep "Dump completed"'
    )
    try:
        os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError as e:
        raise UpdateError(f"The backup folder can't be written to: {e.strerror}")
    try:
        result = subprocess.run(
            ["bash", "-c", script, "backup", container, part, dump],
            capture_output=True,
            text=True,
            timeout=1800,
            env=_docker_env(),
        )
        if result.returncode != 0:
            logger.error(f"Database backup failed: {result.stderr[-2000:]}")
            raise UpdateError("The database backup failed")
        os.rename(part, final)
    except subprocess.TimeoutExpired:
        raise UpdateError("The database backup took longer than 30 minutes")
    finally:
        if os.path.exists(part):
            os.unlink(part)
    # Names sort by time. Only after a good dump, so a failing backup never costs an older one.
    for old in sorted(glob.glob(f"{BACKUP_DIR}/manual_*.sql.gz"))[:-KEEP_BACKUPS]:
        os.unlink(old)
    return final
