"""The adapters the bridge knows, by target name. A new CLI is one file with an Adapter subclass and one line here."""
from .. import core
from .agy import Agy
from .claude import Claude
from .codex import Codex
from .gemini import Gemini

CLASSES = {"codex": Codex, "agy": Agy, "gemini": Gemini, "claude": Claude}
ALIASES = {"antigravity": "agy", "claude-code": "claude", "gemini-cli": "gemini", "openai": "codex", "gpt": "codex"}


def names():
    return list(CLASSES)


def resolve(name):
    n = (name or "").strip().lower()
    return ALIASES.get(n, n)


def get(name, cfg=None):
    n = resolve(name)
    if n not in CLASSES:
        raise core.BridgeError("unknown target %r: the bridge knows %s" % (name, ", ".join(names())), code=2, kind="usage")
    return CLASSES[n](cfg)
