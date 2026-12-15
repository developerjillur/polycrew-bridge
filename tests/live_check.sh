#!/bin/sh
# The done-check: polycrew-bridge on the real CLIs of this Mac (see live_check.py).
exec "${POLYCREW_PYTHON:-python3}" "$(dirname "$0")/live_check.py"
