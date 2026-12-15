"""The one table of the AI CLIs the bridge drives: each one's name, how to get it and how to sign in. Every message that
says a CLI is missing or signed out reads its hint from here. The lines were checked against each CLI's own `--help` and
the npm registry; where a vendor has no command to point at, the line points at the vendor's documentation."""

HOSTS = {
    "codex": {"name": "Codex CLI",
              "install": "npm install -g @openai/codex",
              "signin": "codex login"},
    "claude": {"name": "Claude Code",
               "install": "npm install -g @anthropic-ai/claude-code",
               "signin": "claude auth login (or run `claude` and type /login)"},
    "gemini": {"name": "Gemini CLI",
               "install": "npm install -g @google/gemini-cli",
               "signin": "run `gemini` and pick a sign-in, or set GEMINI_API_KEY"},
    "agy": {"name": "Antigravity CLI (agy)",
            "install": "install Google Antigravity and its `agy` command from Google's download page",
            "signin": "agy login"},
}

FFMPEG = "install ffmpeg with your package manager (for example `brew install ffmpeg` or `apt install ffmpeg`)"


def known(target):
    return HOSTS.get(target) or {}


def install_hint(target):
    """How to get the CLI of a target, or "" for an unknown target."""
    return known(target).get("install", "")


def gone_hint(target):
    """What to do when the vendor no longer serves this CLI for the signed-in account."""
    if target == "gemini":
        return ("Google moved individual Gemini Code Assist accounts to Antigravity: give tasks to `agy`, "
                "or use the Gemini CLI with a Gemini API key (GEMINI_API_KEY)")
    return "give its tasks to another ready CLI"


def signin_hint(target):
    """How to sign in to the CLI of a target, or "" for an unknown target."""
    return known(target).get("signin", "")


def missing_text(target, looked_for=None):
    """The sentence for a target whose CLI is not on the PATH."""
    host = known(target)
    text = "%s is not installed (looked for: %s)" % (target, ", ".join(looked_for or [target]))
    if host:
        text += ". To get it: %s. Then sign in: %s" % (host["install"], host["signin"])
    return text


def signed_out_text(target):
    """The sentence for a target whose CLI is installed but signed out."""
    hint = signin_hint(target)
    return "sign in with: " + hint if hint else "sign in to it in a terminal"
