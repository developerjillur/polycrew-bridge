# Changelog

## 0.13.0 (2026-12-16): first public version

First public version of PolyCrew Bridge.

New in this version:

- `install.sh`: one command for macOS and Linux (Python check, pipx, `pipx install`, then `polycrew setup`). `polycrew setup`: the guided first
  run in seven steps (Python, the AI CLIs with their install and sign-in lines, the command on the PATH, the registry, a question per
  host, connecting, a short check and a "Try this next" box); `--yes`, `--hosts`, `--dry-run`.
- `polycrew connect claude|codex|gemini|antigravity|all [--dry-run] [--remove]`: the bridge as an MCP server and a skill in each host.
  Codex gets `tool_timeout_sec` 3600 and the depth-guard variables forwarded; each host's config is backed up beside itself and put
  back byte for byte on `--remove`. Claude Code, Codex and Antigravity are tested hosts (a live MCP round trip from each); Gemini CLI is experimental.
- `polycrew image generate` and `edit`: pictures from Codex's or Antigravity's image tool, verified by code, with a `meta.json`
  per picture and an optional judge from another model family. Codex's generated pictures are brought into the run's folder.
- `polycrew design`: layered logos, banners and cards rendered with Pillow (optional extra `studio`), with a lint.
- `polycrew check`: claims with no evidence beside them, missing paths, numbers and quotes a cited file does not hold.
- MCP tools `bridge_image`, `bridge_design` and `bridge_check`; a knowledge pack in `polycrew_bridge/knowledge/`.
