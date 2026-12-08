#!/usr/bin/env python3
"""statemap: layered state machine review of a codebase. See SKILL.md."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from smlib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
