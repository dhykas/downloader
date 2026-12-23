#!/bin/sh
# Make the data volume writable for the app user, then drop root.
# (Cloud volumes are often mounted root-owned; Docker Compose bind mounts too.)
set -e
mkdir -p "${DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ]; then
  chown -R app:app "${DATA_DIR:-/data}" 2>/dev/null || true
  exec setpriv --reuid=1000 --regid=1000 --init-groups "$@"
fi
exec "$@"
