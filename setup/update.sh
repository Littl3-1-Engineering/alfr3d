#!/bin/bash
# Updates ALFR3D from a terminal, with the same updater as "Update Now" in the app. Use it when the
# button itself is broken, as it is in v0.4.9 to v0.6.0. Run it in the ALFR3D folder:
#
#   curl -fsSL https://raw.githubusercontent.com/Littl3-1-Engineering/alfr3d/main/setup/update.sh | bash
#
# An optional argument names the release (`bash setup/update.sh v0.6.1`); the default is the latest.
# The updater comes from that release, not from this checkout, so its own faults can't get in the way.
set -euo pipefail

REPO=Littl3-1-Engineering/alfr3d
RAW="https://raw.githubusercontent.com/$REPO"

main() {
    local tag="${1:-}" repo project image work code
    repo="$(pwd -P)"
    if ! [ -f "$repo/docker-compose.yml" ] || ! [ -d "$repo/services/service_api" ]; then
        echo "Run this in the ALFR3D folder (the one with docker-compose.yml)." >&2
        exit 1
    fi
    docker info >/dev/null || { echo "This user can't use Docker. Try again with sudo." >&2; exit 1; }

    if [ -z "$tag" ]; then
        tag="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" |
            sed -n 's/^ *"tag_name": *"\([^"]*\)".*/\1/p')"
    fi
    [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Not a release: '$tag'" >&2; exit 1; }

    project="$(docker compose config --format json | sed -n 's/^  "name": "\([^"]*\)".*/\1/p' | head -1)"
    image="$project-service-updater:latest"
    if [ -n "$(docker ps -q --filter "name=^/$project-updater-run\$")" ]; then
        echo "An update is already running." >&2
        exit 1
    fi

    work="$(mktemp -d)"
    trap 'rm -rf "${work:?}"' EXIT
    curl -fsSL "$RAW/$tag/services/service_updater/Dockerfile" -o "$work/Dockerfile"
    curl -fsSL "$RAW/$tag/services/service_updater/run_update.sh" -o "$work/run_update.sh"
    if ! grep -qx '# updater-handoff: 1' "$work/run_update.sh"; then
        echo "$tag is too old for this script. Its updater has the fault this script works around." >&2
        exit 1
    fi
    docker build -q -t "$image" "$work" >/dev/null

    echo "Updating $repo to $tag. This takes several minutes."
    code=0
    docker run --rm --name "$project-updater-run" \
        -v "$repo:$repo" -v /var/run/docker.sock:/var/run/docker.sock \
        -v "${project}_update_status_data:/status" -v "${project}_db_backups:/backups" \
        -e "TARGET_TAG=$tag" -e "HOST_REPO_PATH=$repo" -e "COMPOSE_PROJECT_NAME=$project" \
        "$image" </dev/null || code=$?
    if [ "$code" -ne 0 ]; then
        echo "The full log: docker run --rm -v ${project}_update_status_data:/status alpine cat /status/update.log" >&2
    fi
    exit "$code"
}

# A function called on the last line: a download that is cut off then runs nothing at all.
main "$@"
