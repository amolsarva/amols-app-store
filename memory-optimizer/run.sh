#!/bin/bash
# Amol's Mac Memory Optimizer: entry point. See README.md.
exec /bin/bash "$(cd "$(dirname "$0")" && pwd)/memory-optimizer.sh" "$@"
