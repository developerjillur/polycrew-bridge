"""Every brand word of the project, in one place. The rest of the code reads these constants, including the texts the tool
prints and the texts it gives to agents, so a rename is a change to this file alone. Standard library only."""
import os

NAME = "PolyCrew Bridge"                    # the product
PACKAGE = "polycrew-bridge"                 # the distribution (PyPI) name
IMPORT = "polycrew_bridge"                  # the import package
COMMAND = "polycrew"                        # the command line
HOME_DIR = ".polycrew"                      # the state folder, under the user's home
ENV_PREFIX = "POLYCREW_"                    # every environment variable of the tool starts with this
ENV_SWITCH = ENV_PREFIX.rstrip("_")         # the bare switch: set to 1 inside a bridged run; off or only to turn the bridge off
PLUGIN = "polycrew-bridge"                  # the Claude Code plugin
MARKETPLACE = "polycrew-local"              # the local Claude Code marketplace the plugin is written into
SKILL = "polycrew-bridge"                   # the skill the plugin carries
MCP_SERVER = "polycrew"                     # the MCP server's name
AUTHOR = "Jillur Rahman"
URL = "https://github.com/developerjillur/polycrew-bridge"

HOME_ENV = ENV_PREFIX + "HOME"              # where the state folder is, when it is not HOME_DIR in the user's home
BIN_ENV = ENV_PREFIX + "BIN"                # the launcher a script or a plugin should call
PYTHON_ENV = ENV_PREFIX + "PYTHON"          # the Python interpreter the launcher and setup.sh use


def env(name):
    """The environment variable of the tool for a short name: env("DEPTH") is POLYCREW_DEPTH."""
    return ENV_PREFIX + name


def default_home():
    """The state folder: the HOME_ENV variable, else HOME_DIR in the user's home (not created here)."""
    return os.environ.get(HOME_ENV) or os.path.join(os.path.expanduser("~"), HOME_DIR)
