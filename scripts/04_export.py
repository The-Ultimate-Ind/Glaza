"""Backward-compatible wrapper for `glaza export`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["export", *sys.argv[1:]]))
