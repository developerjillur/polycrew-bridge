"""The knowledge pack: short craft texts that ship with the package (polycrew_bridge/knowledge/). Each Markdown file opens
with a "Core rules" section that stands alone: that slice is what goes into a prompt. The rest of a file is for the agent
that reads it. Standard library only."""
import json
import os
import re

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "knowledge")
CORE = re.compile(r"^##\s+Core rules\s*$", re.M)
NEXT = re.compile(r"^##\s+", re.M)


def names():
    """The Markdown files of the pack, by name without the ending."""
    try:
        return sorted(f[:-3] for f in os.listdir(DIR) if f.endswith(".md"))
    except OSError:
        return []


def path(name):
    """The path of a pack file by name (`image-craft`, `presets` for platform-presets.json), or None."""
    name = {"presets": "platform-presets.json"}.get(name, name)
    p = os.path.join(DIR, name if name.endswith((".md", ".json")) else name + ".md")
    return p if os.path.isfile(p) else None


def read(name):
    p = path(name)
    if not p:
        raise KeyError("no knowledge file %r (the pack has: %s)" % (name, ", ".join(names()) or "none"))
    with open(p, encoding="utf-8") as f:
        return f.read()


def core_rules(name):
    """The text of a file's "Core rules" section: the numbered rules, without the heading."""
    text = read(name)
    m = CORE.search(text)
    if not m:
        return ""
    rest = text[m.end():]
    n = NEXT.search(rest)
    return (rest[:n.start()] if n else rest).strip()


def presets():
    """The platform presets: a list of dicts (id, platform, use, width, height, safe_zone, source_url, read_on, ...)."""
    with open(path("presets"), encoding="utf-8") as f:
        return json.load(f)


def preset(preset_id):
    """One preset by its id, or None."""
    for p in presets():
        if p.get("id") == preset_id:
            return p
    return None
