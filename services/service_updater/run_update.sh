#!/bin/bash
# Self-service update (todo/todo_selfservice_release_update.md). Runs once in a throwaway container
# started by service-api ("Update Now") or by setup/update.sh, then exits. Not `set -e`: every step
# that can fail is checked, so each failure leaves the previous version running and says why.
#
# Order: preflight, fetch, backup, checkout, build, migrate, recreate, health check. Nothing the
# household uses is touched before "migrate".
set -uo pipefail

# Mounted at the same absolute path as on the host: docker compose resolves relative bind mounts
# (./nginx.conf, ./certs) against this folder and hands the result to the host's daemon.
REPO_DIR="${HOST_REPO_PATH:?HOST_REPO_PATH env var is required}"
TARGET_TAG="${TARGET_TAG:?TARGET_TAG env var is required}"
RUN_ID="${RUN_ID:-}"
STATUS_DIR="${STATUS_DIR:-/status}"
BACKUP_DIR="${BACKUP_DIR:-/backups}"
# The repository update-check reads. Named here instead of using `origin`, which can be an SSH
# address (this container has no keys) or a fork without the release.
REPO_URL="${ALFR3D_REPO_URL:-https://github.com/Littl3-1-Engineering/alfr3d.git}"
HEALTHCHECK_TIMEOUT_SECONDS="${HEALTHCHECK_TIMEOUT_SECONDS:-600}"
HEALTHCHECK_POLL_INTERVAL_SECONDS="${HEALTHCHECK_POLL_INTERVAL_SECONDS:-5}"
UNHEALTHY_GRACE_SECONDS="${UNHEALTHY_GRACE_SECONDS:-90}"
RETRY_DELAY_SECONDS="${RETRY_DELAY_SECONDS:-15}"
MIN_FREE_MB="${MIN_FREE_MB:-4096}"
KEEP_BACKUPS="${KEEP_BACKUPS:-5}"

STATUS_FILE="$STATUS_DIR/update_status.json"
LOCK_FILE="$STATUS_DIR/update.lock"
LOG_FILE="$STATUS_DIR/update.log"
# Exists from just before the images are replaced until the update ends. Left behind by a power cut,
# it tells the next run which version was the last good one.
ROLLBACK_FILE="$STATUS_DIR/rollback.env"
PREV_REF=refs/alfr3d/pre-update

BACKUP_FILE=""
STATE=""
PHASE=preflight
NOTE=""

write_status() {
  STATE="$1" PHASE="$2"
  local message="${3:-}" details="" tmp
  case "$STATE" in failed | rolled_back) details="$(tail -n 40 "$LOG_FILE" 2>/dev/null | tail -c 6000)" ;; esac
  tmp="$(mktemp "$STATUS_DIR/.status.XXXXXX")" || return 1
  jq -n --arg state "$STATE" --arg phase "$PHASE" --arg tag "$TARGET_TAG" --arg message "$message" \
    --arg details "$details" --arg backup_file "$BACKUP_FILE" --arg run_id "$RUN_ID" \
    --arg ts "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    '{state: $state, phase: $phase, target_tag: $tag, message: $message, details: $details,
      backup_file: $backup_file, run_id: $run_id, updated_at: $ts}' >"$tmp"
  chmod 644 "$tmp" # service-api reads this as another user
  mv "$tmp" "$STATUS_FILE"
  echo "[$STATE/$PHASE] $message" | tee -a "$LOG_FILE"
}

fail() {
  write_status failed "$PHASE" "$1"
  exit 1
}

retry() { # retry <attempts> <command...>
  local attempts="$1" n
  shift
  for ((n = 1; n <= attempts; n++)); do
    "$@" >>"$LOG_FILE" 2>&1 && return 0
    [ "$n" -lt "$attempts" ] && sleep "$RETRY_DELAY_SECONDS"
  done
  return 1
}

cd "$REPO_DIR" || {
  echo "Cannot cd to $REPO_DIR" >&2
  exit 1
}

# A second run must not touch the status the first one is writing, so this comes before any write.
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "Another update is already running" >&2
  exit 1
fi

[ -n "${UPDATER_HANDED_OFF:-}" ] || : >"$LOG_FILE"

# The checkout belongs to a host user, and git refuses to work in someone else's repository.
git config --global --replace-all safe.directory '*'
git config --global gc.auto 0
git config --global advice.detachedHead false
OWNER="$(stat -c '%u:%g' "$REPO_DIR")"

# This container is root, so whatever git writes here would lock the host user out of their checkout.
restore_ownership() {
  [ "$OWNER" = "0:0" ] && return
  chown -R "$OWNER" .git 2>/dev/null
  git ls-files -z | xargs -0 -r chown -h "$OWNER" 2>/dev/null
  git ls-files | sed -n 's|/[^/]*$||p' | sort -u | tr '\n' '\0' | xargs -0 -r chown "$OWNER" 2>/dev/null
  [ ! -d backup/pre-update-files ] || chown -R "$OWNER" backup 2>/dev/null
}

on_exit() {
  restore_ownership
  if [ "$STATE" = running ]; then
    write_status failed "$PHASE" "The update stopped unexpectedly during the ${PHASE} step. Try again."
  fi
}
trap on_exit EXIT
trap 'exit 1' TERM INT HUP

# --- checkout -------------------------------------------------------------------------------------

STASHED=""

# Files git would have to overwrite are set aside, never deleted: edits to tracked files go to
# `git stash`, untracked files that the release also contains go to backup/pre-update-files/.
checkout() {
  local ref="$1" file aside
  git checkout -q "$ref" >>"$LOG_FILE" 2>&1 && return 0
  aside="backup/pre-update-files/$(date -u +%Y%m%dT%H%M%SZ)"
  while IFS= read -r -d '' file; do
    if [ -e "$file" ] || [ -L "$file" ]; then
      mkdir -p "$aside/$(dirname "$file")" && mv "$file" "$aside/$file" &&
        NOTE=" Some local files were moved to ${aside}."
    fi
  done < <(git diff --name-only -z --no-renames --diff-filter=A HEAD "$ref")
  if ! git diff --quiet HEAD; then
    git -c user.name=alfr3d -c user.email=updater@localhost stash push \
      -m "alfr3d update to ${TARGET_TAG}" >>"$LOG_FILE" 2>&1 && STASHED=1
    NOTE="${NOTE} Local edits to the code were set aside; \"git stash list\" shows them."
  fi
  git checkout -q "$ref" >>"$LOG_FILE" 2>&1
}

restore_checkout() {
  # The branch only if it still points at the version we came from.
  if [ -n "$PREV_BRANCH" ] && [ "$(git rev-parse -q --verify "refs/heads/$PREV_BRANCH")" = "$PREV_SHA" ]; then
    checkout "$PREV_BRANCH" || return 1
  else
    checkout "$PREV_SHA" || return 1
  fi
  if [ -n "$STASHED" ]; then
    git stash pop >>"$LOG_FILE" 2>&1 && STASHED="" && NOTE=""
  fi
  return 0
}

# --- images ---------------------------------------------------------------------------------------

# Only images built from this repository. A release that also moves a pulled image (mysql, kafka,
# redis, nginx) is outside the rollback: a database never goes back to an older major version anyway.
pre_tag_images() {
  local svc
  for svc in $BUILD_SERVICES; do
    if docker image inspect "${PROJECT_NAME}-${svc}:latest" >/dev/null 2>&1; then
      docker tag "${PROJECT_NAME}-${svc}:latest" "${PROJECT_NAME}-${svc}:pre-update" 2>>"$LOG_FILE" || return 1
    fi
  done
}

rollback_images() {
  local svc
  for svc in $BUILD_SERVICES; do
    if docker image inspect "${PROJECT_NAME}-${svc}:pre-update" >/dev/null 2>&1; then
      docker tag "${PROJECT_NAME}-${svc}:pre-update" "${PROJECT_NAME}-${svc}:latest" 2>>"$LOG_FILE"
    fi
  done
}

# Undo everything done before the containers were touched.
abort_untouched() {
  rollback_images
  if restore_checkout; then rm -f "${ROLLBACK_FILE:?}"; fi
  fail "$1"
}

# --- health ---------------------------------------------------------------------------------------

# One "service<TAB>ok|starting|bad" line for every container of this project's enabled services.
service_health() {
  local expected svc state status ondemand
  expected=" $(docker compose config --services 2>/dev/null | tr '\n' ' ')"
  docker ps -a --filter "label=com.docker.compose.project=${PROJECT_NAME}" \
    --filter label=com.docker.compose.oneoff=False \
    --format '{{.Label "com.docker.compose.service"}}|{{.State}}|{{.Status}}|{{.Label "alfr3d.ondemand"}}' |
    while IFS='|' read -r svc state status ondemand; do
      case "$expected" in *" $svc "*) ;; *) continue ;; esac
      case "$state|$status|$ondemand" in
        running*'(unhealthy)'*) printf '%s\tbad\n' "$svc" ;;
        running*'(health: starting)'* | created*) printf '%s\tstarting\n' "$svc" ;;
        running* | exited*'Exited (0)'*'|true') printf '%s\tok\n' "$svc" ;;
        *) printf '%s\tbad\n' "$svc" ;;
      esac
    done
}

NOT_READY=""
# Services that were already broken before the update can't fail it. The rest must all be healthy;
# one that stays bad for UNHEALTHY_GRACE_SECONDS ends the wait early.
wait_for_healthy() {
  local started now bad_since="" health
  started="$(date +%s)"
  while :; do
    now="$(date +%s)"
    health="$(service_health | awk -F'\t' -v skip=" $BROKEN_BEFORE " 'index(skip, " " $1 " ") == 0')"
    NOT_READY="$(awk -F'\t' '$1 != "" && $2 != "ok" {print $1}' <<<"$health" | paste -sd' ' -)"
    [ -n "$health" ] && [ -z "$NOT_READY" ] && return 0
    if grep -q $'\tbad$' <<<"$health"; then bad_since="${bad_since:-$now}"; else bad_since=""; fi
    if [ -n "$bad_since" ] && [ $((now - bad_since)) -ge "$UNHEALTHY_GRACE_SECONDS" ]; then return 1; fi
    [ $((now - started)) -ge "$HEALTHCHECK_TIMEOUT_SECONDS" ] && return 1
    sleep "$HEALTHCHECK_POLL_INTERVAL_SECONDS"
  done
}

log_not_ready() {
  local svc id
  for svc in $NOT_READY; do
    id="$(docker compose ps -aq "$svc" 2>/dev/null | head -1)"
    [ -n "$id" ] || continue
    echo "--- last lines of ${svc}" >>"$LOG_FILE"
    docker logs --tail 8 "$id" >>"$LOG_FILE" 2>&1
  done
}

roll_back() {
  local reason="$1"
  write_status running rollback "${reason} Going back to the previous version."
  rollback_images
  restore_checkout || fail "${reason} The previous code could not be restored, so this needs a person."
  if retry 3 docker compose up -d && wait_for_healthy; then
    rm -f "${ROLLBACK_FILE:?}"
    write_status rolled_back rollback "${reason} The previous version is running again. The database keeps the new version's structure; a backup from before the update is in ${BACKUP_FILE}."
    exit 1
  fi
  log_not_ready
  fail "${reason} The previous version did not come back healthy either (${NOT_READY:-containers did not start}), so this needs a person. The database backup is ${BACKUP_FILE}."
}

# --- backup ---------------------------------------------------------------------------------------

# Runs mysqldump inside the database container, which always has the client that matches the server.
# Root first; the application user covers a root password that was changed after the install.
dump_database() {
  local part="$1" who
  for who in root app; do
    # shellcheck disable=SC2016 # expanded by the shell in the database container
    docker compose exec -T mysql sh -c '
      if [ "$1" = root ]; then
        export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; set -- -uroot --routines --events
      else
        export MYSQL_PWD="$MYSQL_PASSWORD"; set -- -u"$MYSQL_USER"
      fi
      exec mysqldump "$@" --triggers --single-transaction --quick --no-tablespaces "$MYSQL_DATABASE"' \
      sh "$who" 2>>"$LOG_FILE" | gzip -c >"$part" || continue
    # mysqldump writes this line only when it ran to completion.
    [[ "$(gzip -dc "$part" 2>/dev/null | tail -n 3)" == *"Dump completed"* ]] && return 0
  done
  return 1
}

backup_database() {
  local final part
  mkdir -p "$BACKUP_DIR" || return 1
  final="$BACKUP_DIR/pre_update_$(date -u +%Y%m%dT%H%M%SZ).sql.gz"
  part="$final.part"
  # An unfinished dump that a power cut left behind.
  find "${BACKUP_DIR:?}" -maxdepth 1 -name 'pre_update_*.part' -delete
  if ! (umask 077 && dump_database "$part"); then
    rm -f "${part:?}"
    return 1
  fi
  mv "$part" "$final" || return 1
  BACKUP_FILE="$final"
  # Only after a good dump, so a failing backup never costs an older one.
  find "${BACKUP_DIR:?}" -maxdepth 1 -name 'pre_update_*.sql.gz' | sort -r |
    tail -n +$((KEEP_BACKUPS + 1)) | xargs -r rm -f --
}

# --- preflight ------------------------------------------------------------------------------------

write_status running preflight "Checking this machine"

docker version --format 'Docker {{.Server.Version}}' >>"$LOG_FILE" 2>&1 || fail "Docker can't be reached from the updater. Nothing was changed."

read_compose() {
  COMPOSE_JSON="$(docker compose --profile test --profile tools config --format json 2>>"$LOG_FILE")" || return 1
  PROJECT_NAME="$(jq -r .name <<<"$COMPOSE_JSON")"
  BUILD_SERVICES="$(jq -r '.services | to_entries[] | select(.value.build) | .key' <<<"$COMPOSE_JSON")"
}
read_compose || fail "docker-compose.yml or .env can't be read. Nothing was changed."
BROKEN_BEFORE="$(service_health | awk -F'\t' '$2 == "bad" {print $1}' | paste -sd' ' -)"

# /status is a Docker volume, so this is the disk that images and volumes live on.
free_mb() { df -Pm "$STATUS_DIR" | awk 'NR == 2 {print $4}'; }
if [ "$(free_mb)" -lt "$MIN_FREE_MB" ]; then
  # Only this project's own untagged images and build cache nobody used for a week: Docker can
  # rebuild both.
  docker image prune -f --filter "label=com.docker.compose.project=${PROJECT_NAME}" >>"$LOG_FILE" 2>&1
  docker builder prune -f --filter until=168h >>"$LOG_FILE" 2>&1
  [ "$(free_mb)" -ge "$MIN_FREE_MB" ] ||
    fail "Not enough free disk space: $(free_mb) MB free, ${MIN_FREE_MB} MB needed. Nothing was changed."
fi

# A power cut during a git command leaves its lock behind, and every later one then refuses to run.
find .git -maxdepth 1 -name '*.lock' -mmin +10 -delete 2>/dev/null

# --- fetch ----------------------------------------------------------------------------------------

write_status running fetch "Downloading ${TARGET_TAG}"
# This tag only, and forced: a release tag that moved on GitHub would otherwise be refused ("would
# clobber existing tag"). It needs no history in common with this checkout.
retry 3 git fetch --no-tags --force "$REPO_URL" "+refs/tags/${TARGET_TAG}:refs/tags/${TARGET_TAG}" ||
  fail "${TARGET_TAG} could not be downloaded from GitHub. Check the internet connection and try again. Nothing was changed."

# The release's own updater takes over from here, so a fix to these later steps ships in the release
# that needs it. The marker below keeps out updaters from before the hand-off existed.
# updater-handoff: 1
if [ -z "${UPDATER_HANDED_OFF:-}" ]; then
  if git show "refs/tags/${TARGET_TAG}:services/service_updater/run_update.sh" >/tmp/run_update_next.sh 2>/dev/null &&
    grep -qx '# updater-handoff: 1' /tmp/run_update_next.sh && bash -n /tmp/run_update_next.sh 2>>"$LOG_FILE"; then
    export UPDATER_HANDED_OFF=1
    exec bash /tmp/run_update_next.sh
  fi
fi

# --- backup, checkout, build ----------------------------------------------------------------------

write_status running backup "Backing up the database"
backup_database || fail "The database backup failed, so the update did not start. Nothing was changed."

PREV_SHA="" PREV_BRANCH=""
HEAD_SHA="$(git rev-parse HEAD)"
TAG_SHA="$(git rev-parse "refs/tags/${TARGET_TAG}^{commit}")"
if grep -qxF "TARGET_TAG=${TARGET_TAG}" "$ROLLBACK_FILE" 2>/dev/null &&
  { [ "$HEAD_SHA" = "$TAG_SHA" ] || grep -qxF "PREV_SHA=${HEAD_SHA}" "$ROLLBACK_FILE"; }; then
  # The last run of this same update was cut off. Its starting point is still the last good version,
  # and :latest may already hold half of the new one, so keep that commit and its :pre-update images.
  PREV_SHA="$(sed -n 's/^PREV_SHA=//p' "$ROLLBACK_FILE")"
  PREV_BRANCH="$(sed -n 's/^PREV_BRANCH=//p' "$ROLLBACK_FILE")"
  STASHED="$(sed -n 's/^STASHED=//p' "$ROLLBACK_FILE")"
fi
if ! git cat-file -e "${PREV_SHA:-none}^{commit}" 2>/dev/null; then
  PREV_SHA="$HEAD_SHA"
  PREV_BRANCH="$(git symbolic-ref -q --short HEAD)"
  STASHED=""
  pre_tag_images || fail "The current version's images could not be kept for a rollback. Nothing was changed."
fi
git update-ref "$PREV_REF" "$PREV_SHA" # keeps the commit even if nothing else points to it any more
save_rollback() {
  printf 'TARGET_TAG=%s\nPREV_SHA=%s\nPREV_BRANCH=%s\nSTASHED=%s\n' \
    "$TARGET_TAG" "$PREV_SHA" "$PREV_BRANCH" "$STASHED" >"$ROLLBACK_FILE"
}
save_rollback

# Left on a detached HEAD on purpose: the files must match the release, not whatever a branch has
# moved on to. `git checkout main` brings a developer's checkout back.
checkout "refs/tags/${TARGET_TAG}" ||
  abort_untouched "${TARGET_TAG} could not be checked out. The current version is still running."
save_rollback
restore_ownership

# The release may add services, so read its compose file from here on.
read_compose ||
  abort_untouched "${TARGET_TAG} does not accept this machine's settings (.env). The current version is still running."

write_status running build "Building ${TARGET_TAG}. This takes several minutes."
# Both profiles are named: without them `migrate` and `service-updater` would stay on old images.
retry 2 docker compose --profile test --profile tools build ||
  abort_untouched "${TARGET_TAG} could not be built. The current version is still running."
retry 3 docker compose pull --ignore-buildable --policy missing ||
  abort_untouched "An image that ${TARGET_TAG} needs could not be downloaded. The current version is still running."

# --- migrate, recreate, check ---------------------------------------------------------------------

write_status running migrate "Updating the database"
docker compose --profile test run --rm -T migrate >>"$LOG_FILE" 2>&1 ||
  abort_untouched "The database update failed. The previous version is still running, and a backup from before the update is in ${BACKUP_FILE}."

write_status running recreate "Restarting with ${TARGET_TAG}"
retry 3 docker compose up -d || roll_back "${TARGET_TAG} did not start."

write_status running healthcheck "Waiting for every service to report healthy"
if ! wait_for_healthy; then
  log_not_ready
  roll_back "${TARGET_TAG} did not come up healthy (${NOT_READY:-no containers found})."
fi

rm -f "${ROLLBACK_FILE:?}"
docker image prune -f --filter "label=com.docker.compose.project=${PROJECT_NAME}" >>"$LOG_FILE" 2>&1
[ -n "$BROKEN_BEFORE" ] && NOTE="${NOTE} Already not working before the update: ${BROKEN_BEFORE}."
write_status success 'done' "Updated to ${TARGET_TAG}.${NOTE}"
