"""Backward-compatible wrapper for `glaza score`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["score", *sys.argv[1:]]))
