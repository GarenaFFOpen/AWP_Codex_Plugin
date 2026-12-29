#!/bin/sh
# macOS ships both /bin/sh and osascript; no additional runtime is required.
set -eu
hook_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec /usr/bin/osascript -l JavaScript "$hook_dir/session_start.js"
