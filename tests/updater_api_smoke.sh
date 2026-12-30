#!/bin/bash
# Starts an update and a manual backup from a built service-api image, in a throwaway compose project
# with the mounts docker-compose.yml gives it. The updater asks GitHub for a release that doesn't
# exist, so a "fetch" failure is the pass: every step before it worked.
#
#   bash tests/updater_api_smoke.sh <service-api image>
set -euo pipefail

image="$1"
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
chmod 755 "$work"
project="updsmoke$$"
cd "$work"
# The network default is a project-scoped one, so nothing here can meet a real install.
export COMPOSE_PROJECT_NAME="$project"
trap 'docker compose down -v --timeout 1 >/dev/null 2>&1; rm -rf "${work:?}"' EXIT

mkdir -p services
cp -R "$root/services/service_updater" services/
cat > docker-compose.yml <<YML
services:
  mysql:
    image: mysql:8.0
    environment:
      MYSQL_ROOT_PASSWORD: rootpw  # pragma: allowlist secret
      MYSQL_DATABASE: home
    healthcheck:
      test: ["CMD", "mysql", "-h127.0.0.1", "-uroot", "-prootpw", "home", "-e", "select 1"]
      interval: 1s
      retries: 90
  service-api:
    image: $image
    privileged: true
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - .:/project:ro
      - db_backups:/backups
      - update_status_data:/status:ro
volumes:
  db_backups:
  update_status_data:
YML
git init -q . && git add -A && git -c user.name=t -c user.email=t@example.com commit -qm install

docker compose up -d --wait mysql

cat > smoke.py <<'PY'
import os
import sys
import time

assert os.getuid() == 1000, "the API must not run as root"
sys.path.insert(0, "/app")
import update_service

backup = update_service.back_up_database()
assert os.path.getsize(backup) > 0
print("manual backup:", backup)

assert update_service.claim("v0.0.1")
assert not update_service.claim("v0.0.1")
update_service.launch("v0.0.1")
for _ in range(120):
    status = update_service.current_status()
    if status["state"] != "running":
        break
    time.sleep(1)
print(status)
assert (status["state"], status["phase"]) == ("failed", "fetch"), status
PY
docker compose run --rm -T service-api python /project/smoke.py
echo "ok: the API image can back up the database and start the updater"
