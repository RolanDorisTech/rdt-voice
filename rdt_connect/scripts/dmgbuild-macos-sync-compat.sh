#!/bin/sh
set -eu

if [ "$#" -ne 2 ] || [ "$1" != "--file-system" ]; then
    printf '%s\n' "dmgbuild sync compatibility shim received unexpected arguments." >&2
    exit 64
fi

mount_point=$2

if [ ! -d "$mount_point" ]; then
    printf 'dmgbuild sync compatibility shim: mount point is not a directory: %s\n' "$mount_point" >&2
    exit 66
fi

# dmgbuild 2.0.0 requests GNU sync --file-system. macOS sync flushes
# pending writes globally and accepts no GNU-specific arguments.
if [ -x /bin/sync ]; then
    exec /bin/sync
fi

if [ -x /usr/bin/sync ]; then
    exec /usr/bin/sync
fi

printf '%s\n' "No native macOS sync executable is available." >&2
exit 127
