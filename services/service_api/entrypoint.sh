#!/bin/bash
# Already unprivileged (k8s runAsUser): nothing to prepare, just run.
[ "$(id -u)" = 0 ] || exec "$@"

mkdir -p /tmp/audio /secrets /backups
chown -R 1000:1000 /tmp/audio /secrets
chown 1000:1000 /backups # not its files: the updater's dumps stay readable by root only

# The docker group's number differs from host to host, and without it every docker call is refused.
groups=1000
if [ -S /var/run/docker.sock ]; then
    groups="$groups,$(stat -c %g /var/run/docker.sock)"
fi

export HOME=/home/alfr3d
exec setpriv --reuid=1000 --regid=1000 --groups="$groups" "$@"
