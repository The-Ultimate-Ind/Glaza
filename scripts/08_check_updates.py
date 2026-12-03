"""Backward-compatible wrapper for `glaza update`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["update", *sys.argv[1:]]))
