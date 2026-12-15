#!/bin/sh
# PolyCrew Bridge setup, for a clone: one run puts `polycrew` on the PATH, reads every AI CLI on this machine into the
# registry and installs the Claude Code plugin (relay agents, the skill, the status hook, the MCP server). Safe to run
# again: it updates what is there. Nothing here needs sudo, a package install or a key.
#
#   ./setup.sh               install or update everything
#   ./setup.sh --no-mcp      the plugin without its MCP server (agents, skill and hook only)
#   ./setup.sh --no-hook     the plugin without the SessionStart status lines
#   ./setup.sh --no-claude   only the `polycrew` command, nothing in Claude Code
#   ./setup.sh --full-control   also turn full control on: codex and agy run without sandbox or approval
#   ./setup.sh --check       change nothing: say what is installed
#   ./setup.sh --uninstall   remove the plugin and the `polycrew` link (run records are kept)
set -eu

ROOT="$(cd "$(dirname "$0")" && pwd -P)"
LAUNCHER="$ROOT/bin/polycrew"
BIN_DIR="$HOME/.local/bin"
LINK="$BIN_DIR/polycrew"
MARKET="polycrew-local"
PLUGIN_NAME="polycrew-bridge"
PLUGIN="$PLUGIN_NAME@$MARKET"
MCP_NAME="polycrew"
WITH_CLAUDE=1; MCP_FLAG=""; HOOK_FLAG=""; MODE="install"; FULL=0

for arg in "$@"; do
  case "$arg" in
    --no-claude) WITH_CLAUDE=0 ;;
    --no-mcp) MCP_FLAG="--no-mcp" ;;
    --no-hook) HOOK_FLAG="--no-hook" ;;
    --check) MODE="check" ;;
    --full-control) FULL=1 ;;
    --uninstall) MODE="uninstall" ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "setup.sh: unknown option $arg (see --help)" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }

PY="${POLYCREW_PYTHON:-}"
if [ -z "$PY" ]; then
  # python3 on the PATH first; /usr/bin/python3 last, and on a Mac only where the Command Line Tools make it a real
  # interpreter (without them it is a stub that opens an install dialog)
  for c in python3 python3.13 python3.12 python3.11 python3.10 python3.9 /usr/bin/python3; do
    case "$c" in /usr/bin/python3) [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1 && continue ;; esac
    if command -v "$c" >/dev/null 2>&1 && "$c" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
      PY="$(command -v "$c")"; break
    fi
  done
fi
if [ -z "$PY" ] || ! "$PY" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
  say "Python 3.9+ required. Set POLYCREW_PYTHON to a compatible interpreter."; exit 2
fi
export POLYCREW_PYTHON="$PY"

ORIG_PATH="$PATH"
PATH="$BIN_DIR:/opt/homebrew/bin:/usr/local/bin:$PATH"
BRIDGE_HOME="${POLYCREW_HOME:-$HOME/.polycrew}"
CLAUDE="$(command -v claude 2>/dev/null || true)"

link_is_ours() { [ -L "$LINK" ] && [ "$(readlink "$LINK")" = "$LAUNCHER" ]; }
plugin_installed() { [ -n "$CLAUDE" ] && "$CLAUDE" plugin list 2>/dev/null | grep -q "$PLUGIN"; }
market_added() { [ -n "$CLAUDE" ] && "$CLAUDE" plugin marketplace list 2>/dev/null | grep -q "$MARKET"; }

market_is_ours() {
  "$PY" -I -B - "$BRIDGE_HOME/claude-plugin" "$LAUNCHER" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}" "$MARKET" "$PLUGIN_NAME" "$MCP_NAME" <<'PYTHON'
import json, sys
from pathlib import Path
root, cmd, config = map(Path, sys.argv[1:4])
market, plugin, server = sys.argv[4:7]
try:
    source = json.loads((config / 'plugins/known_marketplaces.json').read_bytes())[market]['source']
    launch = json.loads((root / plugin / '.mcp.json').read_bytes())['mcpServers'][server]['command']
    ok = (source['source'] == 'directory' and Path(source['path']).resolve() == root.resolve()
          and Path(launch).resolve() == cmd.resolve() and (root / '.polycrew-generated').is_file())
except (OSError, ValueError, TypeError, KeyError):
    ok = False
sys.exit(not ok)
PYTHON
}

if [ "$MODE" = "check" ]; then
  step "PolyCrew Bridge check"
  say "Python: $PY"
  if link_is_ours; then say "ok   polycrew link: $LINK"; else say "FIX  polycrew link: not set for this checkout"; fi
  if [ -f "$BRIDGE_HOME/claude-plugin/$PLUGIN_NAME/.claude-plugin/plugin.json" ]; then
    say "ok   generated plugin present (not a live registration check)"
  else
    say "note no generated plugin in this bridge home"
  fi
  say "For a live check that refreshes local state, run polycrew doctor."
  exit 0
fi

if [ "$MODE" = "uninstall" ]; then
  step "Removing PolyCrew Bridge"
  if ! link_is_ours; then say "This checkout does not own the launcher. Nothing removed."; exit 1; fi
  if [ "$WITH_CLAUDE" = 1 ] && { plugin_installed || market_added; }; then
    if ! market_is_ours; then
      say "Cannot verify the marketplace and launcher. Nothing removed. Use --no-claude for the link only."; exit 1
    fi
    if plugin_installed; then "$CLAUDE" plugin uninstall "$PLUGIN"; fi
    if market_added; then "$CLAUDE" plugin marketplace remove "$MARKET"; fi
  fi
  if link_is_ours; then rm "$LINK"; say "removed the link $LINK"; fi
  say "kept: run records and config in $BRIDGE_HOME, and this folder"
  exit 0
fi

step "1/4 The polycrew command"
chmod +x "$LAUNCHER"
mkdir -p "$BIN_DIR"
if ! link_is_ours; then
  if [ -e "$LINK" ] || [ -L "$LINK" ]; then
    say "$LINK already belongs to another installation. Keep it or move it yourself first."; exit 1
  fi
  ln -s "$LAUNCHER" "$LINK"
fi
say "linked $LINK -> $LAUNCHER"
if ! printf '%s' ":${ORIG_PATH}:" | grep -q ":$BIN_DIR:"; then
  say "note: $BIN_DIR is not on your shell's PATH; add it to your shell's rc file to type polycrew in a terminal (the plugin calls polycrew by its full path either way)"
fi

step "2/4 Reading every AI CLI (versions, sign-in, models, limits)"
"$LAUNCHER" status --refresh --compact || true

if [ "$WITH_CLAUDE" = "1" ]; then
  step "3/4 Claude Code plugin (agents, skill, status hook$( [ -z "$MCP_FLAG" ] && printf ', MCP server'))"
  if [ -z "$CLAUDE" ]; then
    say "the claude CLI is not on the PATH: skipped (get Claude Code with: npm install -g @anthropic-ai/claude-code, then run setup again)"
  else
    # shellcheck disable=SC2086
    "$LAUNCHER" integrate --out "$BRIDGE_HOME/claude-plugin" $MCP_FLAG $HOOK_FLAG
    if market_added; then
      "$CLAUDE" plugin marketplace update "$MARKET"
    else
      "$CLAUDE" plugin marketplace add "$BRIDGE_HOME/claude-plugin"
    fi
    if plugin_installed; then
      "$CLAUDE" plugin update "$PLUGIN" || { say "Plugin update failed. No uninstall attempted."; exit 1; }
    else
      "$CLAUDE" plugin install "$PLUGIN"
    fi
  fi
else
  step "3/4 Claude Code plugin: skipped (--no-claude)"
fi

if [ "$FULL" = "1" ]; then
  step "Full control"
  "$LAUNCHER" trust on --yes || say "full control was not changed (run 'polycrew trust on' in a terminal)"
fi

step "4/4 Check"
"$LAUNCHER" doctor || { say "Installation needs attention. See doctor output above."; exit 1; }

cat <<EOF

CLI installed. If the plugin was installed, start a new chat to load it.
Try it:   polycrew status
          polycrew run agy "say hello in one line" --access read --wait   (any ready CLI works in place of agy)
In Claude: "ask Codex to review this file" or "how much limit is left on codex?"
Settings: polycrew config   Remove: ./setup.sh --uninstall
Full control (off by default): polycrew trust on lets codex and agy run without their sandbox or approval steps.
EOF
