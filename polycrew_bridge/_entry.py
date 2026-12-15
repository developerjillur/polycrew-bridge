"""The one entry point, run as a file with `python -I` by bin/polycrew and by the bridge itself (the worker of a run, the
background status refresh). Started this way, neither the caller's working folder nor PYTHONPATH is on the import path:
a package folder or a `json.py` in the project an agent has open can never stand in for the tool's own code. It works
the same from a clone and from an installed wheel: it puts the package's parent folder on the path. Bytecode goes under
the state folder, so the tool's folder stays as it was installed or checked out."""
import importlib
import importlib.util
import os
import sys

PKG = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.dirname(PKG))


def _brand():
    """brand.py read by its path, with no bytecode written, so the pycache prefix can be set before anything else loads."""
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec = importlib.util.spec_from_file_location("_brand", os.path.join(PKG, "brand.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = keep


BRAND = _brand()
sys.pycache_prefix = os.path.join(BRAND.default_home(), "pycache")


def main(argv):
    if len(argv) == 2 and argv[0] == "--worker":
        return importlib.import_module(BRAND.IMPORT + ".worker").main(argv[1])
    return importlib.import_module(BRAND.IMPORT + ".cli").main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
