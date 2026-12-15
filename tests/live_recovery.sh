#!/bin/sh
# The recovery paths on the real CLIs of this Mac (see live_recovery.py). About eight small turns.
exec "${POLYCREW_PYTHON:-python3}" "$(dirname "$0")/live_recovery.py"
