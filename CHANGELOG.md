# Changelog

## 0.13.0 (unreleased): first public version

First public version of PolyCrew Bridge.

New in this version:

- `polycrew image generate` and `edit`: pictures from Codex's or Antigravity's image tool, verified by code, with a `meta.json`
  per picture and an optional judge from another model family. Codex's generated pictures are brought into the run's folder.
- `polycrew design`: layered logos, banners and cards rendered with Pillow (optional extra `studio`), with a lint.
- `polycrew check`: claims with no evidence beside them, missing paths, numbers and quotes a cited file does not hold.
- MCP tools `bridge_image`, `bridge_design` and `bridge_check`; a knowledge pack in `polycrew_bridge/knowledge/`.
