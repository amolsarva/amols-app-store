#!/bin/bash
# Launcher entry: show where things stand and what each command would do. Changes nothing.
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ $# -gt 0 ]; then exec /bin/bash "$DIR/cold.sh" "$@"; fi
/bin/bash "$DIR/cold.sh" status
echo
/bin/bash "$DIR/cold.sh" help
