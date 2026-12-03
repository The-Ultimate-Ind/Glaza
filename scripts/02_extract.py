"""Backward-compatible wrapper for `glaza extract`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["extract", *sys.argv[1:]]))
