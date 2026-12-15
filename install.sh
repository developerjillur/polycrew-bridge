#!/bin/sh
# PolyCrew Bridge installer for macOS and Linux:
#
#   curl -fsSL https://raw.githubusercontent.com/developerjillur/polycrew-bridge/main/install.sh | sh
#   curl -fsSL https://raw.githubusercontent.com/developerjillur/polycrew-bridge/main/install.sh | sh -s -- --yes
#
# It checks Python 3.9 or newer, uses pipx (and offers to install pipx for your user when it is missing), installs the
# bridge from GitHub with pipx and then runs `polycrew setup`, the guided first run. Options: --yes answers yes to every
# question (also the ones `polycrew setup` asks), --dry-run only prints the steps, --help prints this text. Any other option
# (for example --hosts codex,gemini) goes on to `polycrew setup`.
# It never uses sudo, never installs Homebrew and never asks for a key.
# POLYCREW_SOURCE replaces the place the bridge is installed from (a folder or a git URL), POLYCREW_PYTHON the Python.
set -eu

SOURCE="${POLYCREW_SOURCE:-git+https://github.com/developerjillur/polycrew-bridge}"
YES=0; DRY=0; PASS=""

die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

for arg in "$@"; do
  case "$arg" in
    -h|--help)
      say "PolyCrew Bridge installer: checks Python 3.9+, uses pipx, installs the bridge, runs polycrew setup."
      say "Options: --yes (answer yes to every question), --dry-run (print the steps only), any other option goes to polycrew setup."
      say "Environment: POLYCREW_SOURCE (where to install from), POLYCREW_PYTHON (which Python). No sudo, no Homebrew, no key."
      exit 0 ;;
    -y|--yes) YES=1; PASS="$PASS --yes" ;;
    --dry-run) DRY=1 ;;
    *) PASS="$PASS $arg" ;;
  esac
done

# a terminal to ask on: stdin is the script itself when piped from curl, so questions are read from /dev/tty
TTY=0
if [ "$YES" = 0 ] && (: </dev/tty) 2>/dev/null; then TTY=1; fi

ask() {   # ask "question": yes with --yes, else the answer read from the terminal (Enter is yes), no without a terminal
  if [ "$YES" = 1 ]; then say "$1 [Y/n] yes (--yes)"; return 0; fi
  if [ "$TTY" = 0 ]; then say "$1 [Y/n] not asked: no terminal (run again with --yes to say yes)"; return 1; fi
  printf '%s [Y/n] ' "$1"
  read -r answer </dev/tty || return 1
  case "$answer" in ""|y|Y|yes|YES|Yes) return 0 ;; *) return 1 ;; esac
}

say "PolyCrew Bridge installer"
say "This will:"
say "  1. check that Python 3.9 or newer is installed"
say "  2. use pipx (if it is missing, offer to install it for your user with: python3 -m pip install --user pipx)"
say "  3. install the bridge with: pipx install $SOURCE"
say "  4. run: polycrew setup  (finds your AI CLIs and connects the ones you choose)"
say "It needs no sudo, installs no Homebrew and asks for no key."
if [ "$DRY" = 1 ]; then say "Dry run: nothing was changed."; exit 0; fi

# 1. Python
PY="${POLYCREW_PYTHON:-}"
if [ -z "$PY" ]; then
  for c in python3 python3.13 python3.12 python3.11 python3.10 python3.9; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || die "Python 3.9 or newer is needed and was not found. Install it from python.org or your package manager, then run this again."
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1 || die "$PY is older than Python 3.9. Install a newer one, then run this again."
say "ok: $("$PY" -c 'import sys; print("Python %d.%d.%d" % sys.version_info[:3])')"

# 2. pipx
if command -v pipx >/dev/null 2>&1; then
  PIPX="pipx"
elif "$PY" -m pipx --version >/dev/null 2>&1; then
  PIPX="$PY -m pipx"
else
  ask "pipx is not installed. Install it for your user with: $PY -m pip install --user pipx ?" \
    || die "pipx is needed. Install it ($PY -m pip install --user pipx, or brew install pipx, or apt install pipx) and run this again."
  "$PY" -m pip install --user pipx || die "pip could not install pipx for your user (a system-managed Python refuses it). Install pipx with your package manager (brew install pipx or apt install pipx) and run this again."
  PIPX="$PY -m pipx"
fi
say "ok: pipx ($PIPX)"

# 3. the bridge
# shellcheck disable=SC2086
$PIPX install --force "$SOURCE" || die "pipx could not install $SOURCE."

# 4. the guided setup
BIN_DIR="${PIPX_BIN_DIR:-$HOME/.local/bin}"
POLYCREW="$(command -v polycrew 2>/dev/null || true)"
[ -n "$POLYCREW" ] || POLYCREW="$BIN_DIR/polycrew"
[ -x "$POLYCREW" ] || die "the polycrew command was not found after the install (looked on the PATH and in $BIN_DIR)."
say ""
say "Installed. Now: polycrew setup$PASS"
# shellcheck disable=SC2086
if [ "$YES" = 0 ] && [ "$TTY" = 1 ]; then
  "$POLYCREW" setup $PASS </dev/tty || die "polycrew setup did not finish. Run it again with: polycrew setup"
else
  "$POLYCREW" setup $PASS </dev/null || die "polycrew setup did not finish. Run it again with: polycrew setup"
fi
