"""Backward-compatible wrapper for `glaza fetch`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["fetch", *sys.argv[1:]]))
