#!/usr/bin/env python3
"""statemap results MCP server (preview): read-only answers about a built review, over stdio.

Usage: statemap_mcp.py --root /absolute/path/to/the/folder/holding/<name>.statemap.json
The root is always given explicitly: it is never taken from STATEMAP_OUT or the working directory.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from smlib.mcp_bundle import BundleError, BundleStore, log  # noqa: E402
from smlib.mcp_server import serve  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, help="absolute path of the folder that holds the bundles")
    args = ap.parse_args(argv)
    try:
        store = BundleStore(args.root)
        store.stems()  # a name collision fails here, at start-up
    except BundleError as exc:
        log(f"cannot start [{exc.code}]: {exc}")
        if exc.detail:
            log(f"detail: {exc.detail}")
        return 2
    serve(store)
    try:
        sys.stdout.flush()
    except (BrokenPipeError, ValueError, OSError):
        # The client closed its end: point stdout at nothing so shutdown does not raise again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
